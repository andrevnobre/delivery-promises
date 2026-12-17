"""#18: the correct answer to a candidate-interface request, at any scale.

`Expectations` holds a dataset as Arrow and numpy columns (fits L) and answers
`POST /listing` bodies with the oracle's rules via `promise_ref.batch`: rate rows
covering the destination key (Arrow filter), the category's SKUs in relevance order,
their stock, then `batch.listing`, which ends in the oracle's own `assemble`.

A listing names a category or, in Phase 6 (docs/search-protocol.md), a search query
token: then the candidate list is the SKUs the token matches (search_terms.parquet), in
relevance order. Search terms are read on the first search request.

It also applies stock events and rate-table replacements, so it can say what's correct
after W2 and W3, and it backs the oracle candidate (`oracle_server`).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from promise_ref import batch
from promise_ref.calendar import MAX_TIER
from promise_ref.country import UnknownPostalCode, resolve
from promise_ref.drawn import InvalidPolygon, Point, Polygon, valid_point, validate as validate_polygon
from promise_ref.local import LocalOracle
from promise_ref.model import Method, Sku
from promise_ref.oracle import ListingResult
from promise_ref.parquet import load_base, load_geo_base
from promise_ref.postal import InvalidPostalCode

METHODS = {m.value for m in Method}
MAX_LIMIT = 1000


class RequestError(Exception):
    """A 4xx of the candidate interface; `code` is the `error` field."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def result_json(r: ListingResult) -> dict:
    return {
        "total": r.total,
        "tier_counts": list(r.tier_counts),
        "page": [
            {"sku": it.sku, "best_tier": it.best_tier, "methods": {m.value: {"tier": mp.tier, "price": mp.price} for m, mp in it.methods.items()}}
            for it in r.page
        ],
    }


def parse_listing(q: dict) -> dict:
    """Validate a /listing body (docs/candidate-interface.md); raise RequestError("bad_request")."""
    if not isinstance(q, dict):
        raise RequestError("bad_request", "body is not an object")
    for f in ("postal_code", "now"):
        if not isinstance(q.get(f), str):
            raise RequestError("bad_request", f"missing {f}")
    named = [f for f in ("category", "search") if q.get(f) is not None]
    if len(named) != 1 or not isinstance(q[named[0]], str):
        raise RequestError("bad_request", "exactly one of category and search")
    try:
        now = datetime.fromisoformat(q["now"])
    except ValueError as e:
        raise RequestError("bad_request", "now") from e
    if now.tzinfo is None:
        raise RequestError("bad_request", "now has no offset")
    sort = q.get("sort", "relevance")
    offset, limit = q.get("offset", 0), q.get("limit", 48)
    max_tier, methods = q.get("max_tier"), q.get("methods")
    if sort not in ("relevance", "fastest"):
        raise RequestError("bad_request", "sort")
    if not (isinstance(offset, int) and offset >= 0 and isinstance(limit, int) and 1 <= limit <= MAX_LIMIT):
        raise RequestError("bad_request", "offset or limit")
    if max_tier is not None and not (isinstance(max_tier, int) and 0 <= max_tier <= MAX_TIER):
        raise RequestError("bad_request", "max_tier")
    if methods is not None and not (isinstance(methods, list) and all(m in METHODS for m in methods)):
        raise RequestError("bad_request", "methods")
    point = parse_point(q.get("point"))
    return {
        "point": point,
        "category": q.get("category"),
        "search": q.get("search"),
        "postal_code": q["postal_code"],
        "now": now,
        "sort": sort,
        "offset": offset,
        "limit": limit,
        "max_tier": max_tier,
        "methods": None if methods is None else [Method(m) for m in methods],
    }


def parse_point(p) -> Point | None:
    """Phase 7 (docs/geo-protocol.md): an optional {"lat", "lng"} of integer millionths of a degree."""
    if p is None:
        return None
    ok = isinstance(p, dict) and set(p) == {"lat", "lng"} and all(type(p[k]) is int for k in ("lat", "lng"))
    if not ok or not valid_point(Point(p["lat"], p["lng"])):
        raise RequestError("invalid_point", str(p))
    return Point(p["lat"], p["lng"])


def parse_polygon(e: dict) -> Polygon:
    lat, lng = e.get("lat"), e.get("lng")
    if not (isinstance(lat, list) and isinstance(lng, list) and all(type(x) is int for x in lat + lng)):
        raise RequestError("invalid_area", str(e.get("area")))
    poly = Polygon(tuple(lat), tuple(lng))
    try:
        validate_polygon(poly)
    except InvalidPolygon as err:
        raise RequestError("invalid_area", f"{e.get('area')}: {err}") from err
    return poly


class Expectations:
    def __init__(self, directory: Path, geo: bool = False):
        """`geo` adds Phase 7's dark stores, drawn services, areas and dark-store stock (geo_* files)."""
        self.directory = directory
        self.adapter, self.tree, self.holidays, self.locations, self.services = load_base(directory)
        self.rates = pq.read_table(directory / "rate_rows.parquet")
        self.drawn_areas: dict[str, Polygon] = {}
        self.drawn_tables: dict = {}
        if geo:
            geo_locations, geo_services, self.drawn_areas, self.drawn_tables = load_geo_base(directory)
            self.locations = self.locations | geo_locations
            self.services = self.services | geo_services

        sk = pq.read_table(directory / "skus.parquet", columns=["id", "weight", "length", "width", "height", "category", "relevance"])
        cats = pq.read_table(directory / "categories.parquet", columns=["id"])
        self.categories = {c: i for i, c in enumerate(cats["id"].to_pylist())}
        cat_index = pc.index_in(sk["category"], cats["id"]).to_numpy(zero_copy_only=False).astype(np.int64)
        order = np.lexsort((-sk["relevance"].to_numpy(), cat_index))
        self.cat_start = np.concatenate([[0], np.cumsum(np.bincount(cat_index, minlength=len(self.categories)))])
        self.sku_ids = sk["id"].combine_chunks()
        self.sku_index = {}  # filled lazily by sku id, for updates
        self.order = order  # SKU rows grouped by category, relevance descending
        self.dims = np.stack([sk[c].to_numpy() for c in ("weight", "length", "width", "height")], axis=1)

        st = pq.read_table(directory / "stock.parquet")
        if geo:
            st = pa.concat_tables([st, pq.read_table(directory / "geo_stock.parquet").cast(st.schema)])
        row = pc.index_in(st["sku"], self.sku_ids).to_numpy(zero_copy_only=False).astype(np.int64)
        loc_ids = sorted(self.locations)
        self.loc_ids = loc_ids
        loc = pc.index_in(st["location"], pa.array(loc_ids)).to_numpy(zero_copy_only=False).astype(np.int64)
        by = np.argsort(row, kind="stable")
        self.st_loc = loc[by]
        self.st_qty = st["available"].to_numpy()[by]
        self.st_start = np.concatenate([[0], np.cumsum(np.bincount(row, minlength=len(self.sku_ids)))])
        self.overrides: dict[int, dict[str, int]] = {}  # SKU row → full stock, after events
        self.relevance = sk["relevance"].to_numpy()
        self._search: tuple[dict[str, int], np.ndarray, np.ndarray] | None = None

    def search_skus(self, token: str) -> np.ndarray:
        """SKU rows matching a search query token, relevance descending."""
        if self._search is None:
            q = pq.read_table(self.directory / "search_queries.parquet", columns=["id", "skus"])
            index = {t: i for i, t in enumerate(q["id"].to_pylist())}
            start = np.concatenate([[0], np.cumsum(q["skus"].to_numpy())])
            rows = pq.read_table(self.directory / "search_terms.parquet", columns=["sku"])["sku"].to_numpy()
            self._search = (index, start, rows)
        index, start, rows = self._search
        i = index.get(token)
        if i is None:
            raise RequestError("unknown_query", token)
        r = rows[start[i] : start[i + 1]].astype(np.int64)
        return r[np.argsort(-self.relevance[r], kind="stable")]

    # -- state -----------------------------------------------------------------

    def _row(self, sku: str) -> int:
        if sku not in self.sku_index:
            i = pc.index(self.sku_ids, sku).as_py()
            if i < 0:
                raise RequestError("unknown_sku", sku)
            self.sku_index[sku] = i
        return self.sku_index[sku]

    def stock_of(self, i: int) -> dict[str, int]:
        if i in self.overrides:
            return self.overrides[i]
        a, b = self.st_start[i], self.st_start[i + 1]
        return {self.loc_ids[l]: int(q) for l, q in zip(self.st_loc[a:b], self.st_qty[a:b])}

    def apply_events(self, events: Iterable[dict]) -> None:
        """Stock events in order (W2). Validates the whole batch before applying any."""
        events = list(events)
        rows = []
        for e in events:
            if e.get("location") not in self.locations:
                raise RequestError("unknown_location", str(e.get("location")))
            if not isinstance(e.get("available"), int) or e["available"] < 0:
                raise RequestError("bad_request", "available")
            rows.append(self._row(e.get("sku")))
        for i, e in zip(rows, events):
            st = dict(self.stock_of(i))
            st[e["location"]] = e["available"]
            self.overrides[i] = st

    def apply_area_events(self, events: Iterable[dict]) -> None:
        """Area events in order (Phase 7, W2). Validates the whole batch before applying any."""
        events = list(events)
        polys = []
        for e in events:
            if not isinstance(e, dict) or e.get("area") not in self.drawn_areas:
                raise RequestError("unknown_area", str(e.get("area") if isinstance(e, dict) else e))
            polys.append(parse_polygon(e))
        for e, p in zip(events, polys):
            self.drawn_areas[e["area"]] = p

    def replace_service(self, service: str, path: Path) -> None:
        """Every table of `service` replaced by the rows in a Parquet file (W3)."""
        if service not in self.services:
            raise RequestError("unknown_service", service)
        try:
            new = pq.read_table(path).select(self.rates.schema.names).cast(self.rates.schema)
        except (OSError, pa.ArrowException, KeyError) as e:
            raise RequestError("bad_request", f"tables: {e}") from e
        if pc.any(pc.not_equal(new["service"], service)).as_py():
            raise RequestError("bad_request", "rows of another service")
        if not set(new["origin"].unique().to_pylist()) <= set(self.locations):
            raise RequestError("unknown_location", "origin")
        self.rates = pa.concat_tables([self.rates.filter(pc.not_equal(self.rates["service"], service)), new])

    # -- answers ---------------------------------------------------------------

    def listing(self, body: dict) -> dict:
        q = parse_listing(body)
        if q["search"] is not None:
            rows = self.search_skus(q["search"])
        else:
            c = self.categories.get(q["category"])
            if c is None:
                raise RequestError("unknown_category", q["category"])
            rows = self.order[self.cat_start[c] : self.cat_start[c + 1]]
        try:
            key, dest = resolve(self.adapter, self.tree, q["postal_code"])
        except InvalidPostalCode as e:
            raise RequestError("invalid_postal_code", q["postal_code"]) from e
        except UnknownPostalCode as e:
            raise RequestError("unknown_postal_code", q["postal_code"]) from e
        prep = batch.prepare(
            LocalOracle.tables_covering(self.rates, key), self.locations, self.services, self.holidays, self.tree, key, dest, q["now"],
            q["point"], self.drawn_tables, self.drawn_areas,
        )
        ids = self.sku_ids.take(pa.array(rows)).to_pylist()
        skus = [Sku(s, *map(int, self.dims[r])) for s, r in zip(ids, rows)]
        row_of = dict(zip(ids, rows))
        r = batch.listing(
            prep,
            skus,
            lambda s: self.stock_of(int(row_of[s])),
            max_tier=q["max_tier"],
            methods=q["methods"],
            sort=q["sort"],
            offset=q["offset"],
            limit=q["limit"],
        )
        return result_json(r)

    def answer(self, body: dict) -> dict:
        """{"status": 200, "body": …} or {"status": 400, "body": {"error": code}}."""
        try:
            return {"status": 200, "body": self.listing(body)}
        except RequestError as e:
            return {"status": 400, "body": {"error": e.code}}


def write_expected(dataset: Path, workloads: Path, geo: bool = False) -> int:
    """expected.jsonl next to correctness.jsonl: one {"id", "status", "body"} per query."""
    ex = Expectations(dataset, geo=geo)
    n = 0
    with (workloads / "expected.jsonl").open("w") as f:
        for line in (workloads / "correctness.jsonl").read_text().splitlines():
            c = json.loads(line)
            f.write(json.dumps({"id": c["id"]} | ex.answer(c["query"]), separators=(",", ":")) + "\n")
            n += 1
    return n
