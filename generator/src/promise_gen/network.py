"""#9: the fulfilment network: distribution centres, stores that ship, marketplace sellers.

- DCs: the most populous municipalities, skipping any within 300 km of a DC
  already placed, so they spread across the country instead of piling up in São Paulo.
- Stores: municipalities with 100k+ people, drawn by population (a big city
  can have several).
- Sellers: any municipality, drawn by population^0.7: concentrated in big
  cities with a long tail of small towns.

Calendars, cutoffs and handling times are drawn per kind.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import time

from promise_ref.model import MON_FRI, MON_SAT, Location

from .geography import _distance
from .sources import Municipality

SCALES = {
    "S": {"dc": 3, "store": 1, "seller": 1},
    "M": {"dc": 8, "store": 30, "seller": 12},
    "L": {"dc": 20, "store": 300, "seller": 180},
}
DC_SPACING_KM = 300


@dataclass(frozen=True)
class Network:
    locations: list[Location]
    town_of: dict[str, Municipality]  # location id → municipality


def _pick_dcs(towns: list[Municipality], n: int) -> list[Municipality]:
    chosen: list[Municipality] = []
    for t in sorted(towns, key=lambda t: (-(t.population or 0), t.ibge_code)):
        if all(_distance(t, c) >= DC_SPACING_KM for c in chosen):
            chosen.append(t)
            if len(chosen) == n:
                break
    return chosen


def generate_network(municipalities: list[Municipality], scale: str, seed: int) -> Network:
    rng = random.Random(f"{seed}:network")
    counts = SCALES[scale]
    towns = sorted(municipalities, key=lambda t: t.ibge_code)
    locations: list[Location] = []
    town_of: dict[str, Municipality] = {}

    def add(kind: str, i: int, town: Municipality) -> None:
        if kind == "dc":
            weekdays = MON_SAT if rng.random() < 0.3 else MON_FRI
            cutoff = time(rng.choice([14, 15, 16, 17]))
            handling = 0 if rng.random() < 0.3 else 1
            priority = 1
        elif kind == "store":
            weekdays = MON_SAT
            cutoff = time(rng.choice([11, 12, 13, 14, 15, 16]))
            handling = 0 if rng.random() < 0.6 else 1
            priority = 2
        else:
            weekdays = MON_FRI
            cutoff = time(rng.choice([12, 13, 14, 15]))
            handling = rng.choice([1, 1, 2, 2, 3])
            priority = 3
        loc = Location(f"{kind}-{i:03d}", kind, town.ibge_code, weekdays, cutoff, handling, priority)
        locations.append(loc)
        town_of[loc.id] = town

    for i, t in enumerate(_pick_dcs(towns, counts["dc"])):
        add("dc", i, t)
    big = [t for t in towns if (t.population or 0) >= 100_000]
    for i, t in enumerate(rng.choices(big, weights=[t.population for t in big], k=counts["store"])):
        add("store", i, t)
    for i, t in enumerate(rng.choices(towns, weights=[(t.population or 1) ** 0.7 for t in towns], k=counts["seller"])):
        add("seller", i, t)
    return Network(locations, town_of)
