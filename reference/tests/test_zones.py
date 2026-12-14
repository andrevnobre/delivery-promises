"""Zones must be exact: two keys share a zone if and only if their brute-force signatures match."""

import json
import random
from datetime import date, datetime, time
from pathlib import Path

import pytest

from promise_ref.areas import Area, AreaTree
from promise_ref.calendar import Holidays
from promise_ref.countries.brazil import Brazil
from promise_ref.dataset import Dataset, from_json
from promise_ref.model import MON_FRI, Location, Method, RateRow, RateTable, Service, Sku
from promise_ref.oracle import promise
from promise_ref.postal import PostalRange
from promise_ref.zones import build_zones, signature_at

KEYS = 600  # small key space, so every key can be checked


def cut(rng: random.Random, lo: int, hi: int, pieces: int) -> list[tuple[int, int]]:
    """Split [lo, hi] into up to `pieces` consecutive ranges."""
    points = sorted(rng.sample(range(lo + 1, hi + 1), k=min(pieces - 1, hi - lo)))
    bounds = [lo, *points, hi + 1]
    return [(a, b - 1) for a, b in zip(bounds, bounds[1:]) if a <= b - 1]


def random_dataset(seed: int) -> Dataset:
    rng = random.Random(seed)
    tree = AreaTree()
    tree.add(Area("BR", None))
    tree.add(Area("SP", "BR", "America/Sao_Paulo"))
    tree.add(Area("AM", "BR", "America/Manaus"))
    leaves = []
    for i, (a, b) in enumerate(cut(rng, 10, KEYS - 10, 12)):
        if rng.random() < 0.2:
            continue  # a gap in the area map
        state, prefix = rng.choice([("SP", "35"), ("AM", "13")])
        leaf = f"{prefix}{i:05d}"
        tree.add(Area(leaf, state, postal_ranges=(PostalRange(a, b),)))
        leaves.append(leaf)
    tree.validate()

    # Few distinct holiday sets, so some areas share a class and some don't.
    holiday_choices = [date(2027, 1, 25), date(2027, 3, 19), date(2027, 6, 13)]
    holidays = Holidays(
        tree,
        [(date(2027, 4, 21), "BR"), (date(2027, 7, 9), "SP")]
        + [(rng.choice(holiday_choices), leaf) for leaf in leaves if rng.random() < 0.5],
    )

    locations = {
        f"loc-{i}": Location(f"loc-{i}", "dc", rng.choice(leaves), MON_FRI, time(14), 1) for i in range(3)
    }
    services = {}
    for i in range(3):
        restricted = tuple(PostalRange(a, b) for a, b in cut(rng, 0, KEYS, 8) if rng.random() < 0.3)
        services[f"svc-{i}"] = Service(f"svc-{i}", f"carrier-{i}", Method.STANDARD, MON_FRI, 6000, "BRL", restricted)

    tables = {}
    for svc in services:
        for loc in locations:
            if rng.random() < 0.2:
                continue
            rows = []
            for a, b in cut(rng, 0, KEYS, rng.randint(3, 15)):
                if rng.random() < 0.15:
                    continue
                # Small choice sets, so neighbouring rows are often identical and should merge.
                price, transit = rng.choice([(1000, 1), (1500, 2), (2000, 3)])
                rows.append(RateRow(PostalRange(a, b), 0, 1000, price, transit))
                if rng.random() < 0.5:
                    rows.append(RateRow(PostalRange(a, b), 1000, 5000, price + 500, transit))
            tables[(svc, loc)] = RateTable(svc, loc, tuple(rows))

    ds = Dataset(Brazil(), tree, holidays, locations, services, tables, {"x": Sku("x", 100, 1, 1, 1)})
    ds.validate()
    return ds


@pytest.mark.parametrize("include_area", [True, False])
@pytest.mark.parametrize("seed", range(25))
def test_zones_match_brute_force_signatures(seed, include_area):
    ds = random_dataset(seed)
    zmap = build_zones(ds, include_area)
    sig_to_zone: dict = {}
    for key in range(KEYS + 5):
        sig = signature_at(ds, key, include_area)
        zone = zmap.zone_of(key)
        if sig is None:
            assert zone is None, key
            continue
        assert zone is not None, key
        assert zmap.signatures[zone] == sig, key
        # Same signature → same zone (minimal); different signature → different zone (exact).
        assert sig_to_zone.setdefault(sig, zone) == zone, key
    assert len(sig_to_zone) == len(zmap.signatures)


@pytest.mark.parametrize("seed", range(25))
def test_merged_intervals_are_maximal(seed):
    zmap = build_zones(random_dataset(seed))
    for i in range(1, len(zmap.starts)):
        touching = zmap.ends[i - 1] + 1 == zmap.starts[i]
        assert not (touching and zmap.zone_of_interval[i - 1] == zmap.zone_of_interval[i])


@pytest.mark.parametrize("seed", range(10))
def test_area_free_zones_are_never_more(seed):
    ds = random_dataset(seed)
    assert len(build_zones(ds, False).signatures) <= len(build_zones(ds, True).signatures)


GOLDEN = Path(__file__).resolve().parents[2] / "golden"


def test_every_key_of_a_zone_gets_the_same_promise_from_the_oracle():
    """On the golden dataset: interval ends of the same zone are indistinguishable to the oracle."""
    ds = from_json(json.loads((GOLDEN / "dataset.json").read_text()))
    zmap = build_zones(ds, include_area=True)
    nows = [datetime.fromisoformat(n) for n in ("2027-03-08T10:00:00-03:00", "2027-01-22T10:00:00-03:00", "2027-07-08T13:30:00-03:00")]
    for zone in range(len(zmap.signatures)):
        keys = [k for s, e in zmap.intervals(zone) for k in (s, (s + e) // 2, e)]
        for sku in ds.skus:
            for now in nows:
                answers = {repr(promise(ds, sku, f"{k:08d}", now)) for k in keys}
                assert len(answers) == 1, (zone, sku, now)
