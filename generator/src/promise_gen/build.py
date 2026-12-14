"""Assemble a Dataset for one scale from all the generator parts."""

from __future__ import annotations

from pathlib import Path

from promise_ref.areas import Area, AreaTree
from promise_ref.calendar import Holidays
from promise_ref.countries.brazil import Brazil
from promise_ref.dataset import Dataset
from promise_ref.postal import PostalRange

from .carriers import generate_carriers
from .geography import generate_areas
from .holidays import generate_holidays
from .network import generate_network
from .sources import load_municipalities


def build_dataset(raw_dir: Path, scale: str, seed: int = 42, year: int = 2027) -> Dataset:
    ms = load_municipalities(raw_dir)
    areas = generate_areas(ms, seed)
    states = [a.id for a in areas if a.parent == "BR"]
    tree = AreaTree()
    for a in areas:
        tree.add(Area(a.id, a.parent, a.time_zone, tuple(PostalRange(s, e) for s, e in a.postal_ranges)))
    tree.validate()
    holidays = Holidays(tree, generate_holidays(ms, states, year, seed))
    network = generate_network(ms, scale, seed)
    services, tables = generate_carriers(areas, ms, network, seed)
    ds = Dataset(
        adapter=Brazil(),
        tree=tree,
        holidays=holidays,
        locations={loc.id: loc for loc in network.locations},
        services=services,
        tables=tables,
        skus={},
    )
    ds.validate()
    return ds
