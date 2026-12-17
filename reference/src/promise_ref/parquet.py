"""Load a generated dataset from Parquet (docs/dataset-format.md) into a Dataset.

Postal ranges in Parquet are already encoded as keys. Loading builds Python
objects for everything, which is fine for scales S and M; scale L is meant to
be read by the candidates directly.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, time
from pathlib import Path

import pyarrow.parquet as pq

from .areas import Area, AreaTree
from .calendar import Holidays
from .dataset import ADAPTERS, WEEKDAYS, Dataset, InvalidDataset
from .drawn import Polygon
from .model import DrawnRow, DrawnTable, Location, Method, RateRow, RateTable, Service, Sku
from .postal import PostalRange


def _rows(path: Path) -> list[dict]:
    return pq.read_table(path).to_pylist()


def _weekdays(names: list[str]) -> frozenset[int]:
    return frozenset(WEEKDAYS.index(n) for n in names)


def load_base(directory: Path):
    """Everything small: (adapter, tree, holidays, locations, services). Same at every scale."""
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("format") != 2:
        raise InvalidDataset(f"unsupported format {manifest.get('format')}")
    adapter = ADAPTERS[manifest["country"]]

    ranges: dict[str, list[PostalRange]] = defaultdict(list)
    for r in _rows(directory / "area_ranges.parquet"):
        ranges[r["area"]].append(PostalRange(r["key_start"], r["key_end"]))
    tree = AreaTree()
    for a in _rows(directory / "areas.parquet"):
        tree.add(Area(a["id"], a["parent"], a["time_zone"], tuple(ranges.get(a["id"], ()))))
    tree.validate()
    hols = [(h["date"], h["area"]) for h in _rows(directory / "holidays.parquet")]
    if any(not isinstance(d, date) for d, _ in hols):
        raise InvalidDataset("holidays.date must be a date column, not text")
    holidays = Holidays(tree, hols)

    locations = {l["id"]: _location(l) for l in _rows(directory / "locations.parquet")}

    restricted: dict[str, list[PostalRange]] = defaultdict(list)
    for r in _rows(directory / "restricted.parquet"):
        restricted[r["service"]].append(PostalRange(r["key_start"], r["key_end"]))
    services = {s["id"]: _service(s, restricted) for s in _rows(directory / "services.parquet")}
    return adapter, tree, holidays, locations, services


def _location(l: dict) -> Location:
    return Location(
        l["id"], l["kind"], l["area"], _weekdays(l["working_weekdays"]),
        time.fromisoformat(l["cutoff"]), l["handling_days"], l["priority"],
    )


def _service(s: dict, restricted: dict[str, list[PostalRange]]) -> Service:
    return Service(
        s["id"], s["carrier"], Method(s["method"]), _weekdays(s["working_weekdays"]),
        s["cubic_divisor"], s["currency"], tuple(restricted.get(s["id"], ())),
    )


def load_geo_base(directory: Path) -> tuple[dict[str, Location], dict[str, Service], dict[str, Polygon], dict[tuple[str, str], DrawnTable]]:
    """Phase 7's geo_* files (#45): dark stores, drawn services, areas and drawn tables."""
    locations = {l["id"]: _location(l) for l in _rows(directory / "geo_locations.parquet")}
    services = {s["id"]: _service(s, {}) for s in _rows(directory / "geo_services.parquet")}
    areas = {a["id"]: Polygon(tuple(a["lat"]), tuple(a["lng"])) for a in _rows(directory / "geo_areas.parquet")}
    rows: dict[tuple[str, str], list[DrawnRow]] = defaultdict(list)
    for r in _rows(directory / "geo_rate_rows.parquet"):
        rows[(r["service"], r["origin"])].append(DrawnRow(r["area"], r["weight_min"], r["weight_max"], r["price"], r["transit_days"]))
    return locations, services, areas, {k: DrawnTable(k[0], k[1], tuple(v)) for k, v in rows.items()}


def load_parquet(directory: Path, *, with_stock: bool = True, with_geo: bool = False) -> Dataset:
    """`with_geo` adds the drawn areas of Phase 7 (geo_* files) to the postal dataset."""
    adapter, tree, holidays, locations, services = load_base(directory)

    rows: dict[tuple[str, str], list[RateRow]] = defaultdict(list)
    keys: dict[tuple[int, int], PostalRange] = {}
    rr = pq.read_table(directory / "rate_rows.parquet").to_pydict()
    for svc, origin, s, e, wmin, wmax, price, days in zip(
        rr["service"], rr["origin"], rr["key_start"], rr["key_end"],
        rr["weight_min"], rr["weight_max"], rr["price"], rr["transit_days"],
    ):
        k = keys.setdefault((s, e), PostalRange(s, e))  # share range objects across bands and tables
        rows[(svc, origin)].append(RateRow(k, wmin, wmax, price, days))
    tables = {key: RateTable(key[0], key[1], tuple(v)) for key, v in rows.items()}

    sk = pq.read_table(directory / "skus.parquet").to_pydict()
    skus = {
        i: Sku(i, w, l, wd, h)
        for i, w, l, wd, h in zip(sk["id"], sk["weight"], sk["length"], sk["width"], sk["height"])
    }
    stock = {}
    if with_stock:
        st = pq.read_table(directory / "stock.parquet").to_pydict()
        stock = {(s, l): a for s, l, a in zip(st["sku"], st["location"], st["available"])}

    drawn_areas: dict[str, Polygon] = {}
    drawn_tables: dict[tuple[str, str], DrawnTable] = {}
    if with_geo:
        geo_locations, geo_services, drawn_areas, drawn_tables = load_geo_base(directory)
        locations |= geo_locations
        services |= geo_services
        if with_stock:
            st = pq.read_table(directory / "geo_stock.parquet").to_pydict()
            stock |= {(s, l): a for s, l, a in zip(st["sku"], st["location"], st["available"])}

    ds = Dataset(adapter, tree, holidays, locations, services, tables, skus, stock, drawn_areas, drawn_tables)
    ds.validate()
    return ds


def load_categories(directory: Path) -> dict[str, list[str]]:
    """Category id → its SKU ids in relevance order (highest first): the candidate list a
    category listing passes to `oracle.listing` (docs/candidate-interface.md)."""
    sk = pq.read_table(directory / "skus.parquet", columns=["id", "category", "relevance"]).sort_by(
        [("relevance", "descending")]
    )
    out: dict[str, list[str]] = defaultdict(list)
    for sku, cat in zip(sk["id"].to_pylist(), sk["category"].to_pylist()):
        out[cat].append(sku)
    return dict(out)


def load_search(directory: Path) -> dict[str, list[str]]:
    """Search query token → the SKU ids it matches in relevance order (highest first): the
    candidate list of a search listing in Phase 6 (docs/search-protocol.md). A term's `sku`
    is a row of skus.parquet."""
    sk = pq.read_table(directory / "skus.parquet", columns=["id", "relevance"]).to_pydict()
    tokens = pq.read_table(directory / "search_queries.parquet", columns=["id"])["id"].to_pylist()
    terms = pq.read_table(directory / "search_terms.parquet").to_pydict()
    out: dict[str, list[int]] = defaultdict(list)
    for q, row in zip(terms["query"], terms["sku"]):
        out[tokens[q]].append(row)
    return {t: [sk["id"][r] for r in sorted(rows, key=lambda r: -sk["relevance"][r])] for t, rows in out.items()}
