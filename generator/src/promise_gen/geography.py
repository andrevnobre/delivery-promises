"""#7: the area tree, with invented CEP ranges sized by population.

Real: the municipality list, states, coordinates, population, state CEP blocks.
Invented: where each municipality's CEPs fall inside its state's block, and how many.

Rules:
- CEPs are handed out in units of 1,000 keys (one 5-digit prefix), like real
  municipality ranges, which end in -000 and -999.
- Each municipality gets units proportional to population, at least one.
- About 3% of units stay unassigned, scattered, as real blocks have unused prefixes.
- The capital comes first; then a nearest-neighbour walk, so nearby towns get
  nearby CEPs and prefix-based carrier grids follow geography.
- Cities above 1 million people get a second, separate range further along.
- A municipality whose range crosses a gap between a state's blocks gets two ranges.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from promise_ref.countries.brazil import STATE_TIME_ZONES

from .sources import STATE_CEP_BLOCKS, Municipality

UNIT = 1000
UNASSIGNED_SHARE = 0.03
SPLIT_POPULATION = 1_000_000
SPLIT_SHARE = 0.15  # of a big city's units go to its second range
SPLIT_DISTANCE = 10  # the second range comes after this many other municipalities


@dataclass(frozen=True)
class GeneratedArea:
    id: str
    parent: str | None
    time_zone: str | None = None
    postal_ranges: tuple[tuple[int, int], ...] = ()

    def to_json(self) -> dict:
        doc: dict = {"id": self.id, "parent": self.parent}
        if self.time_zone:
            doc["time_zone"] = self.time_zone
        if self.postal_ranges:
            doc["postal_ranges"] = [[f"{a:08d}", f"{b:08d}"] for a, b in self.postal_ranges]
        return doc


def _offset(tz: str) -> float:
    # Brazil has had no daylight saving time since 2019, so any date works.
    return ZoneInfo(tz).utcoffset(datetime(2027, 1, 1)).total_seconds()


def _distance(a: Municipality, b: Municipality) -> float:
    """Haversine, km."""
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def _walk(towns: list[Municipality]) -> list[Municipality]:
    """Capital first, then always the nearest town not yet visited."""
    start = next((t for t in towns if t.capital), max(towns, key=lambda t: t.population or 0))
    order, left = [start], [t for t in towns if t is not start]
    while left:
        here = order[-1]
        nxt = min(left, key=lambda t: (_distance(here, t), t.ibge_code))
        order.append(nxt)
        left.remove(nxt)
    return order


def _apportion(weights: list[int], total: int) -> list[int]:
    """Largest remainder: integer shares of `total`, each at least 1, proportional to weights."""
    n = len(weights)
    extra = total - n
    if extra < 0:
        raise ValueError("not enough units for one per municipality")
    s = sum(weights)
    raw = [w * extra / s for w in weights]
    shares = [math.floor(x) for x in raw]
    by_remainder = sorted(range(n), key=lambda i: (raw[i] - shares[i], -i), reverse=True)
    for i in by_remainder[: extra - sum(shares)]:
        shares[i] += 1
    return [1 + x for x in shares]


def _state_ranges(
    towns: list[Municipality], blocks: list[tuple[int, int]], rng: random.Random
) -> dict[str, list[tuple[int, int]]]:
    units_total = sum((b - a + 1) // UNIT for a, b in blocks)
    assigned = int(units_total * (1 - UNASSIGNED_SHARE))
    order = _walk(towns)
    floor_pop = min(t.population for t in towns if t.population) if any(t.population for t in towns) else 1
    units = _apportion([t.population or floor_pop for t in order], assigned)

    # A sequence of (municipality code or None for unassigned, units).
    seq: list[tuple[str | None, int]] = []
    pending: list[tuple[int, str, int]] = []  # (insert after this many items, code, units)
    for town, u in zip(order, units):
        if (town.population or 0) >= SPLIT_POPULATION and u >= 10:
            second = max(1, round(u * SPLIT_SHARE))
            pending.append((len(seq) + SPLIT_DISTANCE, town.ibge_code, second))
            u -= second
        seq.append((town.ibge_code, u))
        for item in [p for p in pending if p[0] <= len(seq)]:
            seq.append((item[1], item[2]))
            pending.remove(item)
    seq.extend((code, u) for _, code, u in pending)

    # Scatter the unassigned units as gaps between municipalities.
    gaps = units_total - assigned
    for _ in range(gaps):
        i = rng.randrange(1, len(seq) + 1)
        seq.insert(i, (None, 1))

    # Lay the sequence over the state's blocks, unit by unit.
    unit_starts = [a + k * UNIT for a, b in blocks for k in range((b - a + 1) // UNIT)]
    ranges: dict[str, list[tuple[int, int]]] = {}
    pos = 0
    for code, u in seq:
        if code is not None:
            for k in range(pos, pos + u):
                start = unit_starts[k]
                rs = ranges.setdefault(code, [])
                if rs and rs[-1][1] + 1 == start:
                    rs[-1] = (rs[-1][0], start + UNIT - 1)
                else:
                    rs.append((start, start + UNIT - 1))
        pos += u
    assert pos == units_total, (pos, units_total)
    return ranges


def generate_areas(municipalities: list[Municipality], seed: int) -> list[GeneratedArea]:
    rng = random.Random(seed)
    areas = [GeneratedArea("BR", None)]
    areas += [GeneratedArea(uf, "BR", tz) for uf, tz in sorted(STATE_TIME_ZONES.items())]
    by_state: dict[str, list[Municipality]] = {}
    for m in municipalities:
        by_state.setdefault(m.state, []).append(m)

    for uf in sorted(by_state):
        towns = sorted(by_state[uf], key=lambda t: t.ibge_code)
        ranges = _state_ranges(towns, STATE_CEP_BLOCKS[uf], rng)
        state_offset = _offset(STATE_TIME_ZONES[uf])
        for t in towns:
            # Keep the state's zone unless the source's offset differs (Noronha, far west of AM).
            tz = t.time_zone if _offset(t.time_zone) != state_offset else None
            areas.append(GeneratedArea(t.ibge_code, uf, tz, tuple(ranges[t.ibge_code])))
    return areas
