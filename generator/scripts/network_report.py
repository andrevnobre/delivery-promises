"""Build network and rate tables for a scale and print a summary (#9, #10).

    uv run python scripts/network_report.py S M
"""

import sys
import time
from collections import Counter
from pathlib import Path

from promise_gen.build import build_dataset
from promise_gen.sources import load_municipalities
from promise_ref.zones import build_zones

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"


def report(scale: str) -> None:
    t0 = time.perf_counter()
    ds = build_dataset(RAW, scale)
    t_build = time.perf_counter() - t0
    rows = sum(len(t.rows) for t in ds.tables.values())
    kinds = Counter(loc.kind for loc in ds.locations.values())

    t0 = time.perf_counter()
    full = build_zones(ds, include_area=True)
    t_full = time.perf_counter() - t0
    carriers_only = build_zones(ds, include_area=False)

    # Population each origin reaches, per method, read from the carrier-only zones.
    pop = {m.ibge_code: m.population or 0 for m in load_municipalities(RAW)}
    total_pop = sum(pop.values())
    reach: dict[tuple[str, str], int] = Counter()
    for leaf, area in ds.tree.areas.items():
        if not area.postal_ranges:
            continue
        zone = carriers_only.zone_of(area.postal_ranges[0].start)
        if zone is None:
            continue
        seen = {(origin, ds.services[svc].method.value) for svc, origin, _ in carriers_only.signatures[zone][1]}
        for key in seen:
            reach[key] += pop[leaf]

    band_edges = {s.cubic_divisor: set() for s in ds.services.values()}
    for (svc, _), t in ds.tables.items():
        for r in t.rows:
            band_edges[ds.services[svc].cubic_divisor] |= {r.weight_min, r.weight_max}

    print(f"## Scale {scale}\n")
    print(f"- locations: {len(ds.locations)} ({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))})")
    print(f"- rate tables: {len(ds.tables):,}; rows: {rows:,}; built and validated in {t_build:.1f} s")
    print("- tables per service: " + ", ".join(f"{s} {sum(1 for (x, _) in ds.tables if x == s)}" for s in ds.services))
    print("- band edges per cubic divisor: " + "; ".join(f"{d}: {len(e)}" for d, e in sorted(band_edges.items())))
    s = full.stats
    print(f"- zones: {s['zones']:,} full ({s['merged_intervals']:,} intervals, built in {t_full:.1f} s); "
          f"{len(carriers_only.signatures):,} carrier-only")
    for method in ("standard", "express", "same_day"):
        shares = sorted(reach[(o, method)] / total_pop for o in ds.locations)
        print(f"- population reached by {method}: min {shares[0]:.0%}, median {shares[len(shares) // 2]:.0%}, "
              f"max {shares[-1]:.0%} across origins")
    print()


if __name__ == "__main__":
    for scale in sys.argv[1:] or ["S"]:
        report(scale)
