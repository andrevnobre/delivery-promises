"""Generate areas and holidays for Brazil and print a summary (#7, #8).

    uv run python scripts/geography_report.py [seed] [year]

Downloads the public sources into data/raw on first run.
"""

import sys
import time
from collections import Counter
from pathlib import Path

from promise_gen.geography import generate_areas
from promise_gen.holidays import generate_holidays
from promise_ref.dataset import from_json
from promise_ref.zones import area_class

ROOT = Path(__file__).resolve().parents[2]


def main(seed: int = 42, year: int = 2027) -> None:
    from promise_gen.sources import load_municipalities

    t0 = time.perf_counter()
    ms = load_municipalities(ROOT / "data" / "raw")
    areas = generate_areas(ms, seed)
    states = [a.id for a in areas if a.parent == "BR"]
    hols = generate_holidays(ms, states, year, seed)
    ds = from_json({
        "country": "BR",
        "areas": [a.to_json() for a in areas],
        "holidays": [{"date": d.isoformat(), "area": a} for d, a in hols],
        "locations": [], "services": [], "rate_tables": [], "skus": [],
    })
    elapsed = time.perf_counter() - t0

    leaves = [a for a in areas if a.postal_ranges]
    keys = {a.id: sum(e - s + 1 for s, e in a.postal_ranges) for a in leaves}
    ranges = Counter(len(a.postal_ranges) for a in leaves)
    classes = Counter(area_class(ds, a.id) for a in leaves)
    tzs = Counter(ds.tree.time_zone(a.id).key for a in leaves)
    no_pop = [m.name for m in ms if m.population is None]
    names = {m.ibge_code: f"{m.name} ({m.state})" for m in ms}

    print(f"seed {seed}, year {year}, built and validated in {elapsed:.1f} s\n")
    print(f"- municipalities: {len(leaves):,} ({len(no_pop)} without 2022 population: {', '.join(no_pop)})")
    print(f"- CEPs assigned: {sum(keys.values()):,} in {sum(len(a.postal_ranges) for a in leaves):,} ranges")
    print(f"- ranges per municipality: {dict(sorted(ranges.items()))}")
    print(f"- smallest municipality range: {min(keys.values()):,} CEPs; largest: {max(keys.values()):,}")
    print("- largest: " + ", ".join(f"{names[k]} {v:,}" for k, v in sorted(keys.items(), key=lambda x: -x[1])[:5]))
    print(f"- time zones: {dict(tzs.most_common())}")
    print(f"- holidays: {len(hols):,} ({sum(1 for _, a in hols if a == 'BR')} national, "
          f"{sum(1 for _, a in hols if a in states)} state, {sum(1 for _, a in hols if a not in states and a != 'BR'):,} municipal)")
    print(f"- area classes (time zone + holiday set): {len(classes):,} of {len(leaves):,} municipalities")


if __name__ == "__main__":
    main(*(int(x) for x in sys.argv[1:]))
