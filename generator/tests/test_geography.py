import os
from pathlib import Path

import pytest

from promise_gen.geography import UNIT, _apportion, generate_areas
from promise_gen.sources import STATE_CEP_BLOCKS, Municipality
from promise_ref.dataset import from_json

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"


def town(code, state, lat, lon, pop, capital=False, tz="America/Sao_Paulo"):
    return Municipality(code, code, state, lat, lon, capital, tz, pop)


def fake_country():
    """Two states: DF (two blocks, one city) and AC (a few towns, one with its own zone)."""
    return [
        town("5300108", "DF", -15.8, -47.9, 2_800_000, capital=True),
        town("1200401", "AC", -9.97, -67.8, 400_000, capital=True, tz="America/Rio_Branco"),
        town("1200013", "AC", -10.0, -67.0, 20_000, tz="America/Rio_Branco"),
        town("1200054", "AC", -8.0, -72.0, 15_000, tz="America/Rio_Branco"),
        town("1200104", "AC", -10.5, -68.5, None, tz="America/Rio_Branco"),  # no census population
    ]


def as_dataset(areas):
    doc = {
        "country": "BR",
        "areas": [a.to_json() for a in areas],
        "locations": [], "services": [], "rate_tables": [], "skus": [],
    }
    return from_json(doc)  # validates: one root, no overlap, Brazil's checks


def test_apportion_is_proportional_and_exact():
    assert _apportion([1, 1, 2], 10) == [3, 3, 4]
    shares = _apportion([1_000_000, 1000, 1], 100)
    assert sum(shares) == 100 and min(shares) == 1 and shares[0] >= 97


def test_areas_are_valid_and_inside_state_blocks():
    areas = generate_areas(fake_country(), seed=1)
    ds = as_dataset(areas)
    for a in areas:
        if a.postal_ranges:
            blocks = STATE_CEP_BLOCKS[a.parent]
            for s, e in a.postal_ranges:
                assert s % UNIT == 0 and (e + 1) % UNIT == 0
                assert any(bs <= s and e <= be for bs, be in blocks)
    assert ds.tree.leaf_for_key(70_000_000) == "5300108"  # the capital comes first


def test_a_range_crossing_a_block_gap_is_split():
    df = next(a for a in generate_areas(fake_country(), seed=1) if a.id == "5300108")
    assert len(df.postal_ranges) >= 2  # DF has two blocks


def test_time_zone_override_only_when_offset_differs():
    areas = {a.id: a for a in generate_areas(fake_country(), seed=1)}
    assert areas["1200401"].time_zone is None  # same offset as AC's default zone
    assert areas["AC"].time_zone == "America/Rio_Branco"


def test_deterministic():
    assert generate_areas(fake_country(), seed=7) == generate_areas(fake_country(), seed=7)


@pytest.mark.skipif(not (RAW / "municipios.csv").exists() and not os.environ.get("DP_DOWNLOAD"),
                    reason="needs the source data: run scripts/geography_report.py once, or set DP_DOWNLOAD=1")
def test_real_brazil():
    from promise_gen.sources import load_municipalities

    ms = load_municipalities(RAW)
    areas = generate_areas(ms, seed=42)
    ds = as_dataset(areas)
    leaves = [a for a in areas if a.postal_ranges]
    assert len(leaves) == len(ms) == 5571
    # Noronha keeps its own zone; the far west of Amazonas is UTC-5.
    assert ds.tree.time_zone("2605459").key == "America/Noronha"
    assert sum(1 for a in leaves if a.parent == "AM" and a.time_zone) > 0
    # São Paulo city gets roughly its population share of the SP block.
    sp = next(a for a in leaves if a.id == "3550308")
    share = sum(e - s + 1 for s, e in sp.postal_ranges) / 19_000_000
    assert 0.2 < share < 0.3
