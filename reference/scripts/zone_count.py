"""Toy measurement for #3: how many zones does a Brazil-sized key space produce?

Toy data, not the Phase 1 generator: municipalities are random cuts of the CEP
space, carriers use simple grids. The point is the order of magnitude, and how
it reacts to adding carriers and to including the destination area in the zone.

    uv run python scripts/zone_count.py
"""

from __future__ import annotations

import random
import time as clock
from datetime import date, time

from promise_ref.areas import Area, AreaTree
from promise_ref.calendar import Holidays
from promise_ref.countries.brazil import IBGE_STATE_CODES, STATE_TIME_ZONES, Brazil
from promise_ref.dataset import Dataset
from promise_ref.model import MON_FRI, Location, Method, RateRow, RateTable, Service, Sku
from promise_ref.postal import PostalRange
from promise_ref.zones import build_zones

LO, HI = 1_000_000, 99_999_999
MUNICIPALITIES = 5570
LOCATIONS = 20
# States by first CEP digit (see study note 01).
STATES_BY_DIGIT = {
    0: ["SP"], 1: ["SP"], 2: ["RJ", "ES"], 3: ["MG"], 4: ["BA", "SE"], 5: ["PE", "AL", "PB", "RN"],
    6: ["CE", "PI", "MA", "PA", "AM", "AC", "AP", "RR"], 7: ["DF", "GO", "TO", "MT", "RO", "MS"],
    8: ["PR", "SC"], 9: ["RS"],
}  # fmt: skip
IBGE_PREFIX = {uf: code for code, uf in IBGE_STATE_CODES.items()}


def cuts(rng: random.Random, lo: int, hi: int, n: int) -> list[tuple[int, int]]:
    points = sorted(rng.sample(range(lo + 1, hi + 1), n - 1))
    bounds = [lo, *points, hi + 1]
    return [(a, b - 1) for a, b in zip(bounds, bounds[1:])]


def grid(lo: int, hi: int, step: int) -> list[tuple[int, int]]:
    return [(a, min(a + step - 1, hi)) for a in range(lo - lo % step, hi + 1, step) if a + step - 1 >= lo]


def build(rng: random.Random, carriers: list[str]) -> Dataset:
    tree = AreaTree()
    tree.add(Area("BR", None))
    for uf, tz in STATE_TIME_ZONES.items():
        tree.add(Area(uf, "BR", tz))
    municipal = cuts(rng, LO, HI, MUNICIPALITIES)
    leaves = []
    for i, (a, b) in enumerate(municipal):
        uf = rng.choice(STATES_BY_DIGIT[a // 10_000_000])
        leaf = f"{IBGE_PREFIX[uf]}{i:05d}"
        tree.add(Area(leaf, uf, postal_ranges=(PostalRange(a, b),)))
        leaves.append((leaf, a))
    tree.validate()

    year = [date(2027, 1, 1).fromordinal(date(2027, 1, 1).toordinal() + d) for d in range(365)]
    municipal_days = rng.sample(year, 40)  # patron saints, anniversaries...
    hol = [(d, "BR") for d in rng.sample(year, 10)]
    hol += [(rng.choice(year), uf) for uf in STATE_TIME_ZONES]
    hol += [(rng.choice(municipal_days), leaf) for leaf, _ in leaves for _ in range(rng.randint(1, 2))]
    holidays = Holidays(tree, hol)

    origins = rng.sample(leaves, LOCATIONS)
    locations = {f"loc-{i}": Location(f"loc-{i}", "dc", leaf, MON_FRI, time(14), 1) for i, (leaf, _) in enumerate(origins)}
    origin_digit = {f"loc-{i}": a // 10_000_000 for i, (_, a) in enumerate(origins)}

    grids = {
        "A national, 2-digit prefix": grid(LO, HI, 1_000_000),
        "B national, 3-digit prefix": grid(LO, HI, 100_000),
        "C by municipality": municipal,
        "D regional (0-1), 4-digit prefix": grid(LO, 19_999_999, 10_000),
        "E random cuts": cuts(rng, LO, HI, 3000),
    }
    services, tables = {}, {}
    for name in carriers:
        sid = name[0]
        restricted = tuple(PostalRange(a, b) for a, b in rng.sample(grids[name], 200)) if sid == "E" else ()
        services[sid] = Service(sid, sid, Method.STANDARD, MON_FRI, 6000, "BRL", restricted)
        for loc in locations:
            rows = []
            for a, b in grids[name]:
                # Transit grows with distance between first digits; a little noise per range.
                transit = abs(origin_digit[loc] - a // 10_000_000) // 2 + 1 + (rng.random() < 0.1)
                price = 1000 + 300 * transit
                rows.append(RateRow(PostalRange(a, b), 0, 1000, price, transit))
                rows.append(RateRow(PostalRange(a, b), 1000, 5000, price + 500, transit))
            tables[(sid, loc)] = RateTable(sid, loc, tuple(rows))

    return Dataset(Brazil(), tree, holidays, locations, services, tables, {"x": Sku("x", 1, 1, 1, 1)})


def main() -> None:
    names = [
        "A national, 2-digit prefix",
        "B national, 3-digit prefix",
        "C by municipality",
        "D regional (0-1), 4-digit prefix",
        "E random cuts",
    ]
    print(f"{MUNICIPALITIES} municipalities, {LOCATIONS} origins, 2 weight bands per row\n")
    print("| carriers | rows | boundary intervals | merged intervals | zones (with area) | zones (carriers only) | build time |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for n in range(1, len(names) + 1):
        ds = build(random.Random(42), names[:n])
        rows = sum(len(t.rows) for t in ds.tables.values())
        t0 = clock.perf_counter()
        full = build_zones(ds, include_area=True)
        elapsed = clock.perf_counter() - t0
        carriers_only = build_zones(ds, include_area=False)
        label = "+".join(x[0] for x in names[:n])
        s = full.stats
        print(
            f"| {label} | {rows:,} | {s['boundary_intervals']:,} | {s['merged_intervals']:,} | "
            f"{s['zones']:,} | {len(carriers_only.signatures):,} | {elapsed:.1f} s |"
        )


if __name__ == "__main__":
    main()
