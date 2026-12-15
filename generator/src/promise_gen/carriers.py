"""#10: carriers, services and rate tables.

Eight services that slice the country in different ways (see CARRIERS). For
each (service, origin) the carrier serves, one rate table:

- destinations: the carrier's grid of postal ranges;
- transit days: from the distance between origin and the farthest municipality
  in the range (carriers quote conservatively), plus a penalty for the North,
  plus +1 on 15% of routes as noise;
- prices: grow with weight band and distance.
"""

from __future__ import annotations

import bisect
import math
import random
from collections.abc import Iterator
from dataclasses import dataclass, field

from promise_ref.model import MON_FRI, MON_SAT, Location, Method, RateRow, RateTable, Service
from promise_ref.postal import PostalRange

from .geography import GeneratedArea, _distance
from .network import Network
from .sources import STATE_CEP_BLOCKS, Municipality

NORTH = {"AM", "RR", "AP", "AC", "RO", "PA"}
NORTHEAST = {"MA", "PI", "CE", "RN", "PB", "PE", "AL", "SE", "BA"}
SOUTH = {"PR", "SC", "RS"}


@dataclass(frozen=True)
class Carrier:
    id: str
    method: Method
    grid: str  # prefix3, municipality, state, capital_interior, radius
    bands: tuple[int, ...]  # upper limits in grams; band i is (bands[i-1], bands[i]]
    divisor: int
    origins: str  # all, dc_store, dc, south, northeast, metro
    weekdays: frozenset[int] = MON_FRI
    destinations: frozenset[str] | None = None  # states; None = all
    radius_km: float = 0
    base_days: int = 1
    km_per_day: float = 500
    north_penalty: int = 0
    fixed_days: int | None = None
    min_days: int = 0
    price_base: int = 1000
    price_step: int = 500
    price_per_km: float = 0.5
    restricted: str | None = None  # remote_north, risk_areas


CARRIERS = [
    Carrier("economy", Method.STANDARD, "prefix3", (300, 1000, 2000, 5000, 10000, 30000), 6000, "all",
            base_days=2, km_per_day=400, north_penalty=2, price_base=1200, price_step=600, price_per_km=0.6,
            restricted="remote_north"),
    Carrier("post", Method.STANDARD, "municipality", (500, 1000, 2000, 5000, 10000, 30000), 6000, "dc_store",
            weekdays=MON_SAT, base_days=1, km_per_day=500, north_penalty=2, price_base=1500, price_step=700,
            price_per_km=0.8, restricted="risk_areas"),
    Carrier("express", Method.EXPRESS, "capital_interior", (1000, 5000, 10000, 30000), 5000, "dc",
            base_days=0, km_per_day=1000, north_penalty=1, min_days=1, price_base=2500, price_step=1200,
            price_per_km=1.5),
    Carrier("south", Method.STANDARD, "municipality", (1000, 5000, 15000), 6000, "south",
            destinations=frozenset(SOUTH), price_base=1100, price_per_km=0.7),
    Carrier("northeast", Method.STANDARD, "prefix3", (1000, 5000, 15000), 6000, "northeast",
            destinations=frozenset(NORTHEAST), price_base=1100, price_per_km=0.7),
    Carrier("heavy", Method.STANDARD, "state", (10000, 30000, 50000, 100000), 3333, "dc",
            base_days=2, km_per_day=350, north_penalty=2, price_base=4000, price_step=2500, price_per_km=2.0),
    Carrier("sameday", Method.SAME_DAY, "radius", (5000,), 6000, "metro", weekdays=MON_SAT, radius_km=40,
            fixed_days=0, price_base=1500, price_step=0, price_per_km=10),
    Carrier("nextday", Method.EXPRESS, "radius", (2000, 10000), 6000, "dc_store", radius_km=300,
            fixed_days=1, price_base=1800, price_step=800, price_per_km=3),
]


@dataclass
class Geo:
    """Lookups over the generated areas."""

    towns: dict[str, Municipality]
    ranges_of: dict[str, list[tuple[int, int]]]
    _index: list[tuple[int, int, str]] = field(default_factory=list)
    _starts: list[int] = field(default_factory=list)

    @classmethod
    def build(cls, areas: list[GeneratedArea], municipalities: list[Municipality]) -> Geo:
        towns = {m.ibge_code: m for m in municipalities}
        ranges_of = {a.id: list(a.postal_ranges) for a in areas if a.postal_ranges}
        index = sorted((s, e, code) for code, rs in ranges_of.items() for s, e in rs)
        return cls(towns, ranges_of, index, [s for s, _, _ in index])

    def towns_in(self, start: int, end: int) -> list[Municipality]:
        """Municipalities with a range overlapping [start, end]."""
        i = max(0, bisect.bisect_right(self._starts, start) - 1)
        out = []
        while i < len(self._index) and self._index[i][0] <= end:
            s, e, code = self._index[i]
            if e >= start:
                out.append(self.towns[code])
            i += 1
        return out


def _grid(c: Carrier, geo: Geo, origin: Municipality) -> list[tuple[int, int]]:
    states = sorted(c.destinations) if c.destinations else sorted(STATE_CEP_BLOCKS)
    blocks = [(uf, b) for uf in states for b in STATE_CEP_BLOCKS[uf]]
    if c.grid == "state":
        return [b for _, b in blocks]
    if c.grid == "prefix3":
        out = []
        for _, (a, b) in blocks:
            p = a
            while p <= b:
                q = min(b, (p // 100_000 + 1) * 100_000 - 1)
                out.append((p, q))
                p = q + 1
        return out
    if c.grid == "municipality":
        wanted = set(states)
        return sorted(r for code, rs in geo.ranges_of.items() if geo.towns[code].state in wanted for r in rs)
    if c.grid == "capital_interior":
        out = []
        for uf in states:
            in_state = [t for t in geo.towns.values() if t.state == uf]
            if not in_state:
                continue
            capital = next((t for t in in_state if t.capital), max(in_state, key=lambda t: t.population or 0))
            cap = sorted(geo.ranges_of[capital.ibge_code])
            out += cap
            for a, b in STATE_CEP_BLOCKS[uf]:  # the rest of each block, around the capital's ranges
                p = a
                for s, e in cap:
                    if s > b or e < a:
                        continue
                    if p < s:
                        out.append((p, s - 1))
                    p = e + 1
                if p <= b:
                    out.append((p, b))
        return sorted(out)
    if c.grid == "radius":
        near = [code for code, t in geo.towns.items() if _distance(origin, t) <= c.radius_km]
        return sorted(r for code in near for r in geo.ranges_of[code])
    raise ValueError(c.grid)


def _serves(c: Carrier, loc: Location, town: Municipality) -> bool:
    return {
        "all": True,
        "dc_store": loc.kind in ("dc", "store"),
        "dc": loc.kind == "dc",
        "south": town.state in SOUTH | {"SP"},
        "northeast": town.state in NORTHEAST | {"SP"},
        # Same-day only from places that ship the day the order comes in.
        "metro": loc.kind in ("dc", "store") and loc.handling_days == 0 and (town.population or 0) >= 500_000,
    }[c.origins]


def _restricted(c: Carrier, geo: Geo, seed: int) -> tuple[PostalRange, ...]:
    if c.restricted == "remote_north":
        # The interior of the most remote states is not served at all.
        return tuple(
            PostalRange(s, e)
            for code, rs in sorted(geo.ranges_of.items())
            if geo.towns[code].state in {"AM", "RR", "AP", "AC"} and not geo.towns[code].capital
            for s, e in rs
        )
    if c.restricted == "risk_areas":
        # 2% of the 1,000-key units of each city above 1 million people.
        rng = random.Random(f"{seed}:{c.id}:restricted")
        out = []
        for code, rs in sorted(geo.ranges_of.items()):
            if (geo.towns[code].population or 0) < 1_000_000:
                continue
            units = [u for s, e in rs for u in range(s, e + 1, 1000)]
            out += [PostalRange(u, u + 999) for u in sorted(rng.sample(units, max(1, len(units) // 50)))]
        return tuple(out)
    return ()


def generate_services(geo: Geo, seed: int) -> dict[str, Service]:
    return {
        c.id: Service(c.id, c.id, c.method, c.weekdays, c.divisor, "BRL", _restricted(c, geo, seed)) for c in CARRIERS
    }


def iter_tables(geo: Geo, network: Network, seed: int) -> Iterator[RateTable]:
    """One table at a time, so scale L can be written out without holding every row."""
    shared_grids: dict[str, list] = {}
    for c in CARRIERS:
        for loc in network.locations:
            origin = network.town_of[loc.id]
            if not _serves(c, loc, origin):
                continue
            if c.grid == "radius":
                grid = [(PostalRange(s, e), geo.towns_in(s, e)) for s, e in _grid(c, geo, origin)]
            else:  # the same for every origin: build once
                if c.id not in shared_grids:
                    shared_grids[c.id] = [(PostalRange(s, e), geo.towns_in(s, e)) for s, e in _grid(c, geo, origin)]
                grid = shared_grids[c.id]
            rng = random.Random(f"{seed}:{c.id}:{loc.id}")
            rows = []
            for keys, towns in grid:
                if not towns:
                    continue  # only unassigned keys: nothing to deliver to
                dist = max(_distance(origin, t) for t in towns)
                if c.fixed_days is not None:
                    days = c.fixed_days
                else:
                    north = c.north_penalty if any(t.state in NORTH for t in towns) else 0
                    days = c.base_days + math.ceil(dist / c.km_per_day) + north + (rng.random() < 0.15)
                    days = max(c.min_days, days)
                lower = 0
                for i, upper in enumerate(c.bands):
                    price = round((c.price_base + i * c.price_step + dist * c.price_per_km) / 10) * 10
                    rows.append(RateRow(keys, lower, upper, price, days))
                    lower = upper
            yield RateTable(c.id, loc.id, tuple(rows))


def generate_carriers(
    areas: list[GeneratedArea], municipalities: list[Municipality], network: Network, seed: int
) -> tuple[dict[str, Service], dict[tuple[str, str], RateTable]]:
    geo = Geo.build(areas, municipalities)
    tables = {(t.service, t.origin): t for t in iter_tables(geo, network, seed)}
    return generate_services(geo, seed), tables
