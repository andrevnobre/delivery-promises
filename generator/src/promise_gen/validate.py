"""#13: validate a generated dataset: the loader's checks, events, and the oracle on a sample.

The sample draws postal codes by population (not by key: most keys are empty
space, see the data card), SKUs among those with stock, and a time within the
week the events start in. It flags data that would make benchmarks meaningless,
such as most stocked SKUs being deliverable nowhere.
"""

from __future__ import annotations

import json
import random
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq

from promise_ref.oracle import promise
from promise_ref.parquet import load_parquet

from .sources import load_municipalities

MIN_DELIVERABLE = 0.95


def validate_structure(directory: Path) -> dict:
    """For scale L, which doesn't fit in Python objects: checks done in Arrow and numpy.

    - every stock event refers to an existing stock row, and events are in time order;
    - within each rate table, rows sorted by key never overlap: a row starting
      inside the previous one must have the same keys and a higher weight band.
      (Checks neighbours only; the generator never nests ranges.)
    """
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    problems = []
    stock = pq.read_table(directory / "stock.parquet", columns=["sku", "location"])
    ev = pq.read_table(directory / "stock_events.parquet")
    joined = ev.select(["sku", "location"]).join(stock.append_column("ok", pa.array(np.ones(len(stock), bool))), ["sku", "location"])
    missing = len(ev) - pc.sum(joined["ok"].fill_null(False).cast(pa.int64())).as_py()
    if missing:
        problems.append(f"{missing} events refer to stock rows that don't exist")
    ts = ev["ts"].to_numpy()
    if (np.diff(ts.astype("int64")) < 0).any():
        problems.append("events are not in timestamp order")

    rr = pq.read_table(directory / "rate_rows.parquet").sort_by(
        [("service", "ascending"), ("origin", "ascending"), ("key_start", "ascending"), ("weight_min", "ascending")]
    )
    table = pc.binary_join_element_wise(rr["service"], rr["origin"], "|").to_numpy(zero_copy_only=False)
    ks, ke = rr["key_start"].to_numpy(), rr["key_end"].to_numpy()
    wmin, wmax = rr["weight_min"].to_numpy(), rr["weight_max"].to_numpy()
    same = table[1:] == table[:-1]
    inside = ks[1:] <= ke[:-1]
    ok = (ks[1:] == ks[:-1]) & (ke[1:] == ke[:-1]) & (wmin[1:] >= wmax[:-1])
    bad = int((same & inside & ~ok).sum())
    if bad:
        problems.append(f"{bad} overlapping rate rows")
    return {"dataset": directory.name, "rate_rows": len(rr), "stock_events": len(ev), "problems": problems}


def category_summary(directory: Path) -> tuple[dict, list[str]]:
    """#14, every scale, in numpy: categories exist and match their counts, variants share one,
    relevance is a permutation of 0..n-1, traffic weights sum to 1."""
    import numpy as np
    import pyarrow.compute as pc

    problems = []
    sk = pq.read_table(directory / "skus.parquet", columns=["product", "category", "relevance"])
    cats = pq.read_table(directory / "categories.parquet")
    ids = cats["id"].to_numpy(zero_copy_only=False)
    sizes = cats["skus"].to_numpy()
    idx = pc.index_in(sk["category"], cats["id"]).to_numpy(zero_copy_only=False)
    if np.isnan(idx.astype(float)).any():
        problems.append("SKUs in categories that don't exist")
        return {}, problems
    idx = idx.astype(np.int64)
    if not (np.bincount(idx, minlength=len(ids)) == sizes).all():
        problems.append("category sizes don't match their SKUs")
    product = pc.dictionary_encode(sk["product"]).combine_chunks().indices.to_numpy()
    if (np.unique(np.stack([product, idx]), axis=1).shape[1]) != len(np.unique(product)):
        problems.append("variants of a product in different categories")
    rel = sk["relevance"].to_numpy()
    if not (np.sort(rel) == np.arange(len(rel))).all():
        problems.append("relevance is not a permutation of 0..n-1")
    traffic = cats["traffic_weight"].to_numpy()
    if abs(traffic.sum() - 1) > 1e-9 or (np.diff(sizes) > 0).any():
        problems.append("traffic weights don't sum to 1, or categories aren't in size order")
    p50, p90, p99 = np.percentile(sizes, [50, 90, 99])
    summary = {
        "categories": len(ids),
        "skus_min": int(sizes.min()),
        "skus_p50_p90_p99": [int(p50), int(p90), int(p99)],
        "skus_max": int(sizes.max()),
        "skus_per_query_traffic_weighted": round(float((traffic * sizes).sum())),
        "traffic_to_top_100": round(float(traffic[:100].sum()), 3),
    }
    return summary, problems


def search_summary(directory: Path) -> tuple[dict, list[str]]:
    """#37: every scale. Terms match the query sizes, are sorted with no duplicates, SKUs exist."""
    import numpy as np

    q = pq.read_table(directory / "search_queries.parquet")
    t = pq.read_table(directory / "search_terms.parquet")
    n_skus = pq.read_metadata(directory / "skus.parquet").num_rows
    sizes = q["skus"].to_numpy()
    query, sku = t["query"].to_numpy(), t["sku"].to_numpy().astype(np.int64)
    problems = []
    if q["id"].to_pylist() != [f"q-{i:08d}" for i in range(len(q))]:
        problems.append("query ids aren't q-{i:08d} in order")
    if not (np.bincount(query, minlength=len(q)) == sizes).all():
        problems.append("query sizes don't match their terms")
    key = query.astype(np.int64) * n_skus + sku
    if (np.diff(key) <= 0).any():
        problems.append("terms aren't sorted by query then SKU, or have duplicates")
    if sku.min() < 0 or sku.max() >= n_skus:
        problems.append("terms refer to SKUs that don't exist")
    traffic = q["traffic_weight"].to_numpy()
    if abs(traffic.sum() - 1) > 1e-9:
        problems.append("query traffic doesn't sum to 1")
    per_doc = np.bincount(sku, minlength=n_skus)
    return {
        "queries": len(q),
        "terms": len(sku),
        "skus_min_p50_p90_max": [int(sizes.min()), int(np.median(sizes)), int(np.percentile(sizes, 90)), int(sizes.max())],
        "skus_per_query_traffic_weighted": round(float((traffic * sizes).sum())),
        "tokens_per_sku_mean": round(float(per_doc.mean()), 1),
        "skus_without_tokens": round(float((per_doc == 0).mean()), 3),
    }, problems


def history_summary(directory: Path) -> tuple[dict, list[str]]:
    """Shape of the delivery history, and impossible values."""
    import numpy as np

    h = pq.read_table(directory / "delivery_history.parquet").to_pydict()
    dispatch = np.array(h["dispatch_date"], dtype="datetime64[D]")
    promised = np.array(h["promised_date"], dtype="datetime64[D]")
    actual = np.array(h["actual_date"], dtype="datetime64[D]")
    pdays, adays = np.array(h["promised_days"]), np.array(h["actual_days"])
    period = np.array(h["period"])
    problems = []
    if (actual < dispatch).any() or (promised < dispatch).any():
        problems.append("deliveries before dispatch")
    if (dispatch[period == "train"].max() >= dispatch[period == "holdout"].min()):
        problems.append("training and held-out periods overlap")
    routes = {}
    for s, o, a in zip(h["service"], h["origin"], h["dest_area"]):
        routes[(s, o, a)] = routes.get((s, o, a), 0) + 1
    per_route = np.array(list(routes.values()))
    hold = period == "holdout"
    return {
        "shipments": len(pdays),
        "train_share": round(float((~hold).mean()), 3),
        "routes_service_origin_municipality": len(routes),
        "routes_with_under_10_shipments": round(float((per_route < 10).mean()), 3),
        "mean_days_late": round(float((adays - pdays).mean()), 3),
        "on_time_or_early_holdout": round(float((actual[hold] <= promised[hold]).mean()), 3),
        "late_by_3_plus_days": round(float((adays - pdays >= 3).mean()), 3),
    }, problems


def check_history_dates(ds, directory: Path, samples: int, seed: int) -> list[str]:
    """Recompute promised dates with the reference calendar and rate tables, on a sample."""
    from promise_ref.calendar import is_carrier_working_day, move_forward, next_day_where

    h = pq.read_table(directory / "delivery_history.parquet").to_pylist()
    rng = random.Random(f"{seed}:history-check")
    bad = 0
    for row in rng.sample(h, min(samples, len(h))):
        svc = ds.services[row["service"]]
        table = ds.tables[(row["service"], row["origin"])]
        transit = next(r.transit_days for r in table.rows if row["dest_key"] in r.keys and r.weight_min == 0)

        def ok(d):
            return is_carrier_working_day(d, svc, ds.holidays)

        arrival = move_forward(row["dispatch_date"], transit, ok)
        if ds.holidays.is_holiday_at(arrival, row["dest_area"]):
            arrival = next_day_where(arrival, lambda d: ok(d) and not ds.holidays.is_holiday_at(d, row["dest_area"]))
        if transit != row["promised_days"] or arrival != row["promised_date"]:
            bad += 1
    return [f"{bad} sampled shipments disagree with the reference calendar"] if bad else []

def geo_summary(directory: Path) -> tuple[dict, list[str]]:
    """#45: drawn areas, when the geo_* files are there. Every polygon (areas and area events)
    is simple; rows, stock and events name areas, stores and SKUs that exist; events are in
    time order; every buyer point's postal code is in its municipality's ranges."""
    if not (directory / "geo_areas.parquet").exists():
        return {}, []
    from promise_ref.drawn import InvalidPolygon, Polygon, validate as validate_polygon

    problems = []
    areas = pq.read_table(directory / "geo_areas.parquet").to_pylist()
    events = pq.read_table(directory / "geo_area_events.parquet").to_pylist()
    ids = {a["id"] for a in areas}
    for r in areas + events:
        try:
            validate_polygon(Polygon(tuple(r["lat"]), tuple(r["lng"])))
        except InvalidPolygon as e:
            problems.append(f"polygon for {r.get('id') or r.get('area')}: {e}")
    if any(e["area"] not in ids for e in events):
        problems.append("area events name unknown areas")
    if [e["ts"] for e in events] != sorted(e["ts"] for e in events):
        problems.append("area events are not in time order")
    stores = set(pq.read_table(directory / "geo_locations.parquet", columns=["id"])["id"].to_pylist())
    rows = pq.read_table(directory / "geo_rate_rows.parquet").to_pylist()
    if any(r["area"] not in ids or r["origin"] not in stores for r in rows):
        problems.append("drawn rows name unknown areas or stores")
    st = pq.read_table(directory / "geo_stock.parquet", columns=["location"])["location"]
    se = pq.read_table(directory / "geo_stock_events.parquet", columns=["location", "ts"])
    if not set(st.unique().to_pylist()) <= stores or not set(se["location"].unique().to_pylist()) <= stores:
        problems.append("dark-store stock names unknown stores")
    ts = se["ts"].to_numpy()
    if (ts[1:] < ts[:-1]).any():
        problems.append("dark-store stock events are not in time order")
    ranges: dict[str, list[tuple[int, int]]] = {}
    for r in pq.read_table(directory / "area_ranges.parquet").to_pylist():
        ranges.setdefault(r["area"], []).append((r["key_start"], r["key_end"]))
    pts = pq.read_table(directory / "geo_points.parquet").to_pylist()
    bad = sum(1 for p in pts if not any(s <= int(p["postal_code"]) <= e for s, e in ranges.get(p["municipality"], [])))
    if bad:
        problems.append(f"{bad} buyer points have a postal code outside their municipality")
    return {
        "stores": len(stores),
        "areas": len(areas),
        "vertices": sum(len(a["lat"]) for a in areas),
        "area_events": len(events),
        "points": len(pts),
    }, problems


def validate(directory: Path, raw_dir: Path, samples: int, seed: int) -> dict:
    if json.loads((directory / "manifest.json").read_text())["scale"] == "L":
        report = validate_structure(directory)
        report["history"], more = history_summary(directory)
        report["categories"], more_c = category_summary(directory)
        report["search"], more_s = search_summary(directory)
        report["geo"], more_g = geo_summary(directory)
        report["problems"] += more + more_c + more_s + more_g
        return report
    t0 = time.perf_counter()
    ds = load_parquet(directory)  # runs Dataset.validate()
    load_s = time.perf_counter() - t0
    manifest = json.loads((directory / "manifest.json").read_text())
    problems = []

    ev = pq.read_table(directory / "stock_events.parquet").to_pydict()
    missing = sum(1 for s, l in zip(ev["sku"], ev["location"]) if (s, l) not in ds.stock)
    if missing:
        problems.append(f"{missing} events refer to stock rows that don't exist")
    if ev["ts"] != sorted(ev["ts"]):
        problems.append("events are not in timestamp order")

    rng = random.Random(f"{seed}:validate")
    pop = {m.ibge_code: m.population or 1 for m in load_municipalities(raw_dir)}
    leaves = [a for a in ds.tree.areas.values() if a.postal_ranges]
    weights = [pop[a.id] for a in leaves]
    stocked = sorted({s for (s, _), q in ds.stock.items() if q > 0})
    start = datetime.fromisoformat(manifest["events_start"])

    tiers, methods, undeliverable = Counter(), Counter(), []
    t0 = time.perf_counter()
    for _ in range(samples):
        area = rng.choices(leaves, weights)[0]
        r = rng.choice(area.postal_ranges)
        key = rng.randint(r.start, r.end)
        sku = rng.choice(stocked)
        now = start + timedelta(minutes=rng.randrange(7 * 24 * 60))
        p = promise(ds, sku, f"{key:08d}", now)
        best = p.best_tier()
        if best is None:
            undeliverable.append(sku)
        else:
            tiers[best] += 1
        methods.update(m.value for m in p.methods)
    oracle_s = time.perf_counter() - t0

    heaviest = Counter()  # service → largest weight any of its tables accepts
    for t in ds.tables.values():
        heaviest[t.service] = max(heaviest[t.service], max((r.weight_max for r in t.rows), default=0))

    def too_big(sku_id: str) -> bool:
        sku = ds.skus[sku_id]
        return all(sku.billable_weight(s) > heaviest[s.id] for s in ds.services.values())

    big = sum(1 for s in set(undeliverable) if too_big(s))
    share = 1 - len(undeliverable) / samples
    if share < MIN_DELIVERABLE:
        problems.append(f"only {share:.1%} of sampled (SKU, postal code) pairs are deliverable")

    history, more = history_summary(directory)
    categories, more_c = category_summary(directory)
    search, more_s = search_summary(directory)
    geo, more_g = geo_summary(directory)
    problems += more + more_c + more_s + more_g + check_history_dates(ds, directory, samples, seed)

    return {
        "dataset": directory.name,
        "history": history,
        "categories": categories,
        "search": search,
        "geo": geo,
        "load_seconds": round(load_s, 1),
        "samples": samples,
        "oracle_ms_per_promise": round(1000 * oracle_s / samples, 2),
        "deliverable": round(share, 4),
        "undeliverable_because_too_big": big,
        "best_tier_histogram": dict(sorted(tiers.items())),
        "share_with_method": {m: round(c / samples, 3) for m, c in methods.most_common()},
        "problems": problems,
    }
