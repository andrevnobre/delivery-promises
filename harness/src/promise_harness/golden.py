"""#18: the golden cases through the candidate interface.

Candidates read Parquet and answer category listings, while `golden/` is a JSON dataset
with explicit SKU lists. This writes the golden dataset as Parquet (format 2) with two
categories, and restates every case as a `/listing` request:

- category c-00000000 holds the SKUs every golden listing case uses, in their order
  (ghost, pillow, book, phone); c-00000001 holds the rest;
- listing cases: the same query on c-00000000, expected output as written by hand;
- promise cases: the SKU's category, unfiltered, relevance order, limit 1000; only the
  SKU's item is compared (best tier, and per method tier and price; dates, locations and
  services aren't part of the interface's output);
- error cases about postal codes, plus an unknown category. `unknown_sku` and
  `duplicate_sku` can't be expressed by a category listing.

For Phase 6 (docs/search-protocol.md) the dataset also has two search query tokens with
the same SKUs as the two categories (q-00000000 as c-00000000, q-00000001 as c-00000001),
and `golden_checks(search=True)` restates every case with `search` instead of `category`,
plus an unknown query token.

Expected values come from cases.json, derived by hand, never from an implementation.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from promise_ref.dataset import WEEKDAYS, from_json

GOLDEN = Path(__file__).resolve().parents[3] / "golden"
LISTED = "c-00000000"
OTHERS = "c-00000001"
TOKEN = {LISTED: "q-00000000", OTHERS: "q-00000001"}


def _w(table: pa.Table, path: Path) -> None:
    pq.write_table(table, path, compression="zstd")


def write_golden_dataset(out: Path) -> None:
    cases = json.loads((GOLDEN / "cases.json").read_text())
    doc = json.loads((GOLDEN / cases["dataset"]).read_text())
    ds = from_json(doc)
    out.mkdir(parents=True, exist_ok=True)

    areas = list(ds.tree.areas.values())
    _w(pa.table({"id": [a.id for a in areas], "parent": [a.parent for a in areas], "time_zone": [a.time_zone for a in areas]},
                schema=pa.schema([("id", pa.string()), ("parent", pa.string()), ("time_zone", pa.string())])), out / "areas.parquet")
    rr = [(a.id, r.start, r.end) for a in areas for r in a.postal_ranges]
    _w(pa.table({"area": [r[0] for r in rr], "key_start": [r[1] for r in rr], "key_end": [r[2] for r in rr]}), out / "area_ranges.parquet")
    _w(pa.table({"date": [date.fromisoformat(h["date"]) for h in doc["holidays"]], "area": [h["area"] for h in doc["holidays"]]}), out / "holidays.parquet")
    locs = list(ds.locations.values())
    _w(pa.table({
        "id": [l.id for l in locs], "kind": [l.kind for l in locs], "area": [l.area for l in locs],
        "working_weekdays": [[WEEKDAYS[d] for d in sorted(l.working_weekdays)] for l in locs],
        "cutoff": [l.cutoff.strftime("%H:%M") for l in locs], "handling_days": [l.handling_days for l in locs],
        "priority": [l.priority for l in locs],
    }), out / "locations.parquet")
    svcs = list(ds.services.values())
    _w(pa.table({
        "id": [s.id for s in svcs], "carrier": [s.carrier for s in svcs], "method": [s.method.value for s in svcs],
        "working_weekdays": [[WEEKDAYS[d] for d in sorted(s.working_weekdays)] for s in svcs],
        "cubic_divisor": [s.cubic_divisor for s in svcs], "currency": [s.currency for s in svcs],
    }), out / "services.parquet")
    res = [(s.id, r.start, r.end) for s in svcs for r in s.restricted]
    _w(pa.table({"service": [r[0] for r in res], "key_start": [r[1] for r in res], "key_end": [r[2] for r in res]},
                schema=pa.schema([("service", pa.string()), ("key_start", pa.int64()), ("key_end", pa.int64())])), out / "restricted.parquet")
    rows = [(k[0], k[1], r) for k, t in ds.tables.items() for r in t.rows]
    _w(pa.table({
        "service": [r[0] for r in rows], "origin": [r[1] for r in rows],
        "key_start": [r[2].keys.start for r in rows], "key_end": [r[2].keys.end for r in rows],
        "weight_min": [r[2].weight_min for r in rows], "weight_max": [r[2].weight_max for r in rows],
        "price": [r[2].price for r in rows], "transit_days": [r[2].transit_days for r in rows],
    }), out / "rate_rows.parquet")

    listed = cases["listing_cases"][0]["query"]["skus"]
    assert all(c["query"]["skus"] == listed for c in cases["listing_cases"]), "golden listing cases must share one SKU list"
    others = [s for s in ds.skus if s not in listed]
    order = listed + others  # relevance: highest first, unique
    skus = [ds.skus[s] for s in order]
    _w(pa.table({
        "id": [s.id for s in skus], "product": [s.id for s in skus], "weight": [s.weight for s in skus],
        "length": [s.length for s in skus], "width": [s.width for s in skus], "height": [s.height for s in skus],
        "category": [LISTED if s.id in listed else OTHERS for s in skus],
        "relevance": [len(order) - 1 - i for i in range(len(order))],
    }).sort_by("id"), out / "skus.parquet")
    _w(pa.table({"id": [LISTED, OTHERS], "skus": [len(listed), len(others)], "traffic_weight": [0.5, 0.5]}), out / "categories.parquet")
    by_id = sorted(order)  # skus.parquet is sorted by id: a SKU's row is its place here
    terms = sorted((q, by_id.index(sku)) for q, group in enumerate((listed, others)) for sku in group)
    _w(pa.table({"id": [TOKEN[LISTED], TOKEN[OTHERS]], "kind": ["clustered", "clustered"], "skus": [len(listed), len(others)],
                 "traffic_weight": [0.5, 0.5]}), out / "search_queries.parquet")
    _w(pa.table({"query": pa.array([t[0] for t in terms], pa.int32()), "sku": pa.array([t[1] for t in terms], pa.int32())}),
       out / "search_terms.parquet")
    st = sorted(ds.stock.items())
    _w(pa.table({"sku": [k[0] for k, _ in st], "location": [k[1] for k, _ in st], "available": [v for _, v in st]}), out / "stock.parquet")
    _w(pa.table({"ts": pa.array([], pa.timestamp("ms", tz="UTC")), "sku": pa.array([], pa.string()),
                 "location": pa.array([], pa.string()), "available": pa.array([], pa.int64())}), out / "stock_events.parquet")
    manifest = {
        "format": 2, "country": doc["country"], "scale": "golden", "seed": 0, "year": 2027,
        "events_start": "2027-03-08T10:00:00-03:00",
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*.parquet"))},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def golden_checks(search: bool = False) -> list[dict]:
    """[{"name", "query", "expect"}]; expect is {"status", "body"} or {"status", "item"} (one SKU's item).
    With `search`, the same cases name the search token of each category instead."""
    if search:
        out = []
        for c in golden_checks():
            q = dict(c["query"])
            cat = q.pop("category")
            if cat in TOKEN:
                out.append(c | {"name": f"search/{c['name']}", "query": q | {"search": TOKEN[cat]}})
        out.append({
            "name": "search/error/unknown-query",
            "query": {"search": "q-99999999", "postal_code": "01310-100", "now": "2027-03-08T10:00:00-03:00", "sort": "relevance", "offset": 0, "limit": 48},
            "expect": {"status": 400, "body": {"error": "unknown_query"}},
        })
        return out
    cases = json.loads((GOLDEN / "cases.json").read_text())
    listed = cases["listing_cases"][0]["query"]["skus"]
    out = []
    for c in cases["listing_cases"]:
        q = {k: v for k, v in c["query"].items() if k != "skus"} | {"category": LISTED}
        out.append({"name": f"listing/{c['name']}", "query": q, "expect": {"status": 200, "body": c["expect"]}})
    for c in cases["promise_cases"]:
        cat = LISTED if c["sku"] in listed else OTHERS
        q = {"category": cat, "postal_code": c["postal_code"], "now": c["now"], "sort": "relevance", "offset": 0, "limit": 1000}
        e = c["expect"]
        item = {"sku": c["sku"], "best_tier": e["best_tier"], "methods": {m: {"tier": v["tier"], "price": v["price"]} for m, v in e["methods"].items()}}
        out.append({"name": f"promise/{c['name']}", "query": q, "expect": {"status": 200, "item": item}})
    for c in cases["error_cases"]:
        if c["error"] in ("unknown_postal_code", "invalid_postal_code"):
            pcode = c.get("postal_code") or c["query"]["postal_code"]
            now = c.get("now") or c["query"]["now"]
            q = {"category": LISTED, "postal_code": pcode, "now": now, "sort": "relevance", "offset": 0, "limit": 48}
            out.append({"name": f"error/{c['name']}", "query": q, "expect": {"status": 400, "body": {"error": c["error"]}}})
    out.append({
        "name": "error/unknown-category",
        "query": {"category": "c-99999999", "postal_code": "01310-100", "now": "2027-03-08T10:00:00-03:00", "sort": "relevance", "offset": 0, "limit": 48},
        "expect": {"status": 400, "body": {"error": "unknown_category"}},
    })
    return out
