"""#13: write a whole dataset to Parquet, streaming the big parts. Format: docs/dataset-format.md."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from promise_ref.dataset import WEEKDAYS

from .carriers import Geo, generate_services, iter_tables
from .catalog import EVENTS, SKUS, generate_catalog, generate_events, generate_stock
from .categories import generate_categories
from .geography import generate_areas
from .history import generate_history
from .holidays import generate_holidays
from .network import generate_network
from .geo import CUTOFF, METHOD, SERVICE, WEEKDAYS as GEO_WEEKDAYS, WEIGHT_MAX, generate_geo, buyer_points
from .search import write_queries
from .sources import MUNICIPALITIES_SHA256, MUNICIPALITIES_URL, POPULATION_URL, load_municipalities

FORMAT_VERSION = 2
EVENTS_START = "2027-03-08T10:00:00-03:00"  # a Monday, mid-morning in São Paulo
RATE_SCHEMA = pa.schema(
    [
        ("service", pa.string()),
        ("origin", pa.string()),
        ("key_start", pa.int64()),
        ("key_end", pa.int64()),
        ("weight_min", pa.int64()),
        ("weight_max", pa.int64()),
        ("price", pa.int64()),
        ("transit_days", pa.int64()),
    ]
)


def _write(table: pa.Table, path: Path) -> None:
    pq.write_table(table, path, compression="zstd")


def _days(weekdays: frozenset[int]) -> list[str]:
    return [WEEKDAYS[d] for d in sorted(weekdays)]


def _ids(prefix: str, n: int) -> pa.Array:
    return pa.array([f"{prefix}{i:08d}" for i in range(n)], pa.string())


def file_hashes(out: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*.parquet"))}


def add_queries(out: Path) -> dict:
    """#37: add the search files to a dataset generated before them. Same bytes as a fresh generation."""
    manifest = json.loads((out / "manifest.json").read_text())
    scale, seed = manifest["scale"], manifest["seed"]
    kinds = pq.read_table(out / "locations.parquet", columns=["kind"]).column("kind").to_pylist()
    popularity = generate_catalog(SKUS[scale], kinds.count("seller"), seed).popularity
    manifest["counts"] |= write_queries(out, popularity, seed)
    manifest["files"] = file_hashes(out)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def add_geo(raw_dir: Path, out: Path) -> dict:
    """#45: add the drawn-area files (geo_*) to a dataset. Format: docs/dataset-format.md, section "Drawn areas"."""
    manifest = json.loads((out / "manifest.json").read_text())
    scale, seed = manifest["scale"], manifest["seed"]
    ms = load_municipalities(raw_dir)
    kinds = pq.read_table(out / "locations.parquet", columns=["kind"]).column("kind").to_pylist()
    cat = generate_catalog(SKUS[scale], kinds.count("seller"), seed)
    start = datetime.fromisoformat(manifest["events_start"])
    g = generate_geo(ms, cat, scale, start, seed)
    currency = pq.read_table(out / "services.parquet", columns=["currency"]).column("currency")[0].as_py()
    micro = pa.int64()
    stores = g.stores
    _write(
        pa.table(
            {
                "id": [s.id for s in stores],
                "kind": ["store"] * len(stores),
                "area": [s.area for s in stores],
                "working_weekdays": [_days(GEO_WEEKDAYS)] * len(stores),
                "cutoff": [CUTOFF] * len(stores),
                "handling_days": pa.array([0] * len(stores), pa.int64()),
                "priority": pa.array([0] * len(stores), pa.int64()),
                "lat": pa.array([s.lat for s in stores], micro),
                "lng": pa.array([s.lng for s in stores], micro),
            }
        ),
        out / "geo_locations.parquet",
    )
    _write(
        pa.table(
            {
                "id": [SERVICE],
                "carrier": [SERVICE],
                "method": [METHOD.value],
                "working_weekdays": [_days(GEO_WEEKDAYS)],
                "cubic_divisor": pa.array([6000], pa.int64()),
                "currency": [currency],
            }
        ),
        out / "geo_services.parquet",
    )
    ids = list(g.areas)
    _write(
        pa.table(
            {
                "id": ids,
                "lat": pa.array([g.areas[a].lat.tolist() for a in ids], pa.list_(micro)),
                "lng": pa.array([g.areas[a].lng.tolist() for a in ids], pa.list_(micro)),
            }
        ),
        out / "geo_areas.parquet",
    )
    n = len(g.rows)
    _write(
        pa.table(
            {
                "service": [SERVICE] * n,
                "origin": [r.origin for r in g.rows],
                "area": [r.area for r in g.rows],
                "weight_min": pa.array([0] * n, pa.int64()),
                "weight_max": pa.array([WEIGHT_MAX] * n, pa.int64()),
                "price": pa.array([r.price for r in g.rows], pa.int64()),
                "transit_days": pa.array([0] * n, pa.int64()),
            }
        ),
        out / "geo_rate_rows.parquet",
    )
    sku_ids = _ids("sku-", len(cat))
    loc_ids = pa.array([s.id for s in stores], pa.string())
    st = g.stock
    _write(
        pa.table({"sku": sku_ids.take(pa.array(st.sku)), "location": loc_ids.take(pa.array(st.location)), "available": st.available}),
        out / "geo_stock.parquet",
    )
    _write(
        pa.table(
            {
                "ts": pa.array(g.stock_events_ts, pa.timestamp("ms", tz="UTC")),
                "sku": sku_ids.take(pa.array(st.sku[g.stock_events_row])),
                "location": loc_ids.take(pa.array(st.location[g.stock_events_row])),
                "available": g.stock_events_available,
            }
        ),
        out / "geo_stock_events.parquet",
    )
    ev = g.area_events
    _write(
        pa.table(
            {
                "ts": pa.array(np.array([e.ts for e in ev], dtype="datetime64[ms]"), pa.timestamp("ms", tz="UTC")),
                "area": [e.area for e in ev],
                "lat": pa.array([e.polygon.lat.tolist() for e in ev], pa.list_(micro)),
                "lng": pa.array([e.polygon.lng.tolist() for e in ev], pa.list_(micro)),
            }
        ),
        out / "geo_area_events.parquet",
    )
    codes, lat, lng, muni = buyer_points(ms, generate_areas(ms, seed), scale, seed)
    _write(
        pa.table({"postal_code": codes, "lat": pa.array(lat, micro), "lng": pa.array(lng, micro), "municipality": muni}),
        out / "geo_points.parquet",
    )
    manifest["counts"] |= {
        "geo_locations": len(stores),
        "geo_areas": len(ids),
        "geo_vertices": int(sum(len(p.lat) for p in g.areas.values())),
        "geo_rate_rows": n,
        "geo_stock_rows": len(st.sku),
        "geo_stock_events": len(g.stock_events_row),
        "geo_area_events": len(ev),
        "geo_points": len(codes),
    }
    manifest["files"] = file_hashes(out)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def write_dataset(raw_dir: Path, out: Path, scale: str, seed: int = 42, year: int = 2027) -> dict:
    t0 = time.perf_counter()
    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}

    ms = load_municipalities(raw_dir)
    areas = generate_areas(ms, seed)
    _write(
        pa.table(
            {
                "id": [a.id for a in areas],
                "parent": [a.parent for a in areas],
                "time_zone": [a.time_zone for a in areas],
            }
        ),
        out / "areas.parquet",
    )
    ranges = [(a.id, s, e) for a in areas for s, e in a.postal_ranges]
    _write(
        pa.table({"area": [r[0] for r in ranges], "key_start": [r[1] for r in ranges], "key_end": [r[2] for r in ranges]}),
        out / "area_ranges.parquet",
    )
    states = [a.id for a in areas if a.parent == "BR"]
    hols = generate_holidays(ms, states, year, seed)
    _write(pa.table({"date": [d for d, _ in hols], "area": [a for _, a in hols]}), out / "holidays.parquet")
    counts |= {"areas": len(areas), "area_ranges": len(ranges), "holidays": len(hols)}

    network = generate_network(ms, scale, seed)
    locs = network.locations
    _write(
        pa.table(
            {
                "id": [l.id for l in locs],
                "kind": [l.kind for l in locs],
                "area": [l.area for l in locs],
                "working_weekdays": [_days(l.working_weekdays) for l in locs],
                "cutoff": [l.cutoff.strftime("%H:%M") for l in locs],
                "handling_days": [l.handling_days for l in locs],
                "priority": [l.priority for l in locs],
            }
        ),
        out / "locations.parquet",
    )
    counts["locations"] = len(locs)

    geo = Geo.build(areas, ms)
    services = generate_services(geo, seed)
    svcs = list(services.values())
    _write(
        pa.table(
            {
                "id": [s.id for s in svcs],
                "carrier": [s.carrier for s in svcs],
                "method": [s.method.value for s in svcs],
                "working_weekdays": [_days(s.working_weekdays) for s in svcs],
                "cubic_divisor": [s.cubic_divisor for s in svcs],
                "currency": [s.currency for s in svcs],
            }
        ),
        out / "services.parquet",
    )
    restricted = [(s.id, r.start, r.end) for s in svcs for r in s.restricted]
    _write(
        pa.table(
            {"service": [r[0] for r in restricted], "key_start": [r[1] for r in restricted], "key_end": [r[2] for r in restricted]},
            schema=pa.schema([("service", pa.string()), ("key_start", pa.int64()), ("key_end", pa.int64())]),
        ),
        out / "restricted.parquet",
    )

    n_rows = n_tables = 0
    with pq.ParquetWriter(out / "rate_rows.parquet", RATE_SCHEMA, compression="zstd") as writer:
        for t in iter_tables(geo, network, seed):
            n = len(t.rows)
            writer.write_table(
                pa.table(
                    {
                        "service": [t.service] * n,
                        "origin": [t.origin] * n,
                        "key_start": [r.keys.start for r in t.rows],
                        "key_end": [r.keys.end for r in t.rows],
                        "weight_min": [r.weight_min for r in t.rows],
                        "weight_max": [r.weight_max for r in t.rows],
                        "price": [r.price for r in t.rows],
                        "transit_days": [r.transit_days for r in t.rows],
                    },
                    schema=RATE_SCHEMA,
                )
            )
            n_rows += n
            n_tables += 1
    counts |= {"services": len(svcs), "restricted": len(restricted), "rate_tables": n_tables, "rate_rows": n_rows}

    kinds = [l.kind for l in locs]
    cat = generate_catalog(SKUS[scale], kinds.count("seller"), seed)
    sku_ids = _ids("sku-", len(cat))
    cats = generate_categories(cat, seed)
    cat_ids = _ids("c-", len(cats))
    _write(
        pa.table(
            {
                "id": sku_ids,
                "product": _ids("p-", int(cat.product.max()) + 1).take(pa.array(cat.product)),
                "weight": cat.weight,
                "length": cat.length,
                "width": cat.width,
                "height": cat.height,
                "category": cat_ids.take(pa.array(cats.sku_category)),
                "relevance": cats.relevance,
            }
        ),
        out / "skus.parquet",
    )
    _write(pa.table({"id": cat_ids, "skus": cats.sizes, "traffic_weight": cats.traffic}), out / "categories.parquet")
    loc_ids = pa.array([l.id for l in locs], pa.string())
    stock = generate_stock(cat, kinds, scale, seed)
    _write(
        pa.table({"sku": sku_ids.take(pa.array(stock.sku)), "location": loc_ids.take(pa.array(stock.location)), "available": stock.available}),
        out / "stock.parquet",
    )
    events = generate_events(cat, stock, EVENTS[scale], datetime.fromisoformat(EVENTS_START), seed)
    _write(
        pa.table(
            {
                "ts": pa.array(events.ts, pa.timestamp("ms", tz="UTC")),
                "sku": sku_ids.take(pa.array(stock.sku[events.row])),
                "location": loc_ids.take(pa.array(stock.location[events.row])),
                "available": events.available,
            }
        ),
        out / "stock_events.parquet",
    )
    counts |= {
        "products": int(cat.product.max()) + 1,
        "categories": len(cats),
        "skus": len(cat),
        "stock_rows": len(stock.sku),
        "skus_with_stock": int(len(np.unique(stock.sku[stock.available > 0]))),
        "stock_events": len(events.row),
    }

    counts |= generate_history(out, scale, seed, ms)
    counts |= write_queries(out, cat.popularity, seed)

    manifest = {
        "format": FORMAT_VERSION,
        "country": "BR",
        "scale": scale,
        "seed": seed,
        "year": year,
        "events_start": EVENTS_START,
        "sources": {
            "municipalities": {"url": MUNICIPALITIES_URL, "sha256": MUNICIPALITIES_SHA256},
            "population": {"url": POPULATION_URL},
        },
        "counts": counts,
        "files": file_hashes(out),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    manifest["generation_seconds"] = round(time.perf_counter() - t0, 1)  # not written: it would break determinism
    return manifest
