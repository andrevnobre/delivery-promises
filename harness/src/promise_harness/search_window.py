"""Phase 6 design question: if an external search hands over its results 1,000 at a time,
how many rounds does the delivery promise need before a filtered page is full?

No search is built. A search result is a set of SKUs in relevance order, of two kinds:

- scattered: N SKUs drawn uniformly from the catalog (a broad text query);
- clustered: whole categories, drawn at random until N SKUs (a query that hits a few
  related categories).

For a sample of (postal code, now) from the M-7 correctness queries, the oracle's batch
promise gives every SKU's best tier, overall and for express or same day. For each result
set and filter: the share of eligible SKUs, the rounds of 1,000 needed to fill page 1
(48 items) in relevance order, and how many eligible SKUs sit outside the first window.

    uv run python -m promise_harness.search_window M --seed 7 --samples 30
"""

from __future__ import annotations

import argparse
import json
import math
import random
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from promise_ref import batch
from promise_ref.country import resolve
from promise_ref.parquet import load_categories, load_parquet

ROOT = Path(__file__).resolve().parents[3]
WINDOW = 1_000
PAGE = 48
SIZES = [1_000, 3_000, 10_000, 30_000, 100_000, 300_000, 1_000_000]
FILTERS = {
    "none": (None, None),
    "max_tier 0": (0, None),
    "max_tier 1": (1, None),
    "max_tier 2": (2, None),
    "methods express|same_day": (None, ["express", "same_day"]),
    "methods + max_tier 1": (1, ["express", "same_day"]),
}
NO = 99  # tier of an undeliverable SKU


def tiers_for(ds, prep, sku_ids, stock_by_sku, methods):
    """Best tier per SKU (NO if undeliverable), memoized on (stocked locations, dimensions)."""
    memo = {}
    out = np.full(len(sku_ids), NO, dtype=np.int16)
    for i, sid in enumerate(sku_ids):
        sku = ds.skus[sid]
        st = stock_by_sku.get(sid)
        if not st:
            continue
        k = (st, sku.weight, sku.length, sku.width, sku.height)
        t = memo.get(k)
        if t is None:
            p = batch.promise(prep, sku, dict(st))
            bt = p.best_tier(methods)
            t = memo[k] = NO if bt is None else bt
        out[i] = t
    return out


def rounds_to_fill(eligible: np.ndarray) -> tuple[int, bool]:
    """Windows of 1,000 the loop asks for before page 1 is full, or before the results run out."""
    pos = np.flatnonzero(eligible)
    if len(pos) < PAGE:
        return math.ceil(len(eligible) / WINDOW), False
    return int(pos[PAGE - 1] // WINDOW + 1), True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scale", choices=["S", "M", "L"])
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--samples", type=int, default=30)
    ap.add_argument("--sets", type=int, default=5, help="result sets per size and kind")
    a = ap.parse_args()
    if a.seed == 42:
        raise SystemExit("seed 42 is for measurement only")
    name = f"{a.scale}-{a.seed}"
    d = ROOT / "data" / "generated" / name
    ds = load_parquet(d)
    cats = load_categories(d)
    sk = pq.read_table(d / "skus.parquet", columns=["id", "relevance"]).to_pydict()
    order = [s for _, s in sorted(zip(sk["relevance"], sk["id"]), reverse=True)]  # relevance, highest first
    rank = {s: i for i, s in enumerate(order)}
    stock_by_sku: dict[str, list] = {}
    for (s, loc), n in ds.stock.items():
        if n >= 1:
            stock_by_sku.setdefault(s, []).append((loc, n))
    stock_by_sku = {s: tuple(sorted(v)) for s, v in stock_by_sku.items()}

    queries = [json.loads(l)["query"] for l in (ROOT / "data" / "workloads" / name / "correctness.jsonl").read_text().splitlines()]
    rng = random.Random(a.seed)
    samples = rng.sample(queries, a.samples)
    cat_list = list(cats.values())
    n_cat = len(order)

    acc: dict[tuple, list] = {}
    for qi, q in enumerate(samples):
        key, dest = resolve(ds.adapter, ds.tree, q["postal_code"])
        now = datetime.fromisoformat(q["now"])
        prep = batch.prepare(ds.tables, ds.locations, ds.services, ds.holidays, ds.tree, key, dest, now)
        all_t = tiers_for(ds, prep, order, stock_by_sku, None)
        fast_t = tiers_for(ds, prep, order, stock_by_sku, ["express", "same_day"])
        for kind in ("scattered", "clustered"):
            for n in SIZES:
                if n > n_cat:
                    continue
                for _ in range(a.sets):
                    if kind == "scattered":
                        idx = np.sort(np.array(rng.sample(range(n_cat), n)))
                    else:
                        picked, tot = [], 0
                        for c in rng.sample(cat_list, len(cat_list)):
                            picked.append(c)
                            tot += len(c)
                            if tot >= n:
                                break
                        idx = np.sort(np.array([rank[s] for c in picked for s in c]))
                    for fname, (mt, methods) in FILTERS.items():
                        t = (fast_t if methods else all_t)[idx]
                        elig = t < NO if mt is None else t <= mt
                        rounds, fills = rounds_to_fill(elig)
                        outside = 1 - elig[:WINDOW].sum() / elig.sum() if elig.any() else np.nan
                        acc.setdefault((kind, n, fname), []).append(
                            (len(idx), elig.mean(), rounds, fills, elig[:WINDOW].sum() >= PAGE, outside)
                        )
        print(f"sample {qi + 1}/{len(samples)}", flush=True)

    out = []
    for (kind, n, fname), rows in sorted(acc.items(), key=lambda x: (x[0][0], x[0][1], list(FILTERS).index(x[0][2]))):
        r = np.array(rows, dtype=float)
        out.append({
            "kind": kind, "size": n, "filter": fname, "n": len(rows),
            "mean_size": float(r[:, 0].mean()),
            "eligible": float(r[:, 1].mean()),
            "page1_full_in_1_window": float(r[:, 4].mean()),
            "rounds_p50": float(np.median(r[:, 2])), "rounds_p90": float(np.percentile(r[:, 2], 90)),
            "rounds_max": float(r[:, 2].max()),
            "never_fills": float(1 - r[:, 3].mean()),
            "eligible_outside_window": float(np.nanmean(r[:, 5])) if not np.isnan(r[:, 5]).all() else None,
        })
    path = ROOT / "data" / f"search-window-{name}.json"
    path.write_text(json.dumps(out, indent=1))
    print(path)


if __name__ == "__main__":
    main()
