import json
import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from promise_gen.catalog import NO_STOCK, generate_catalog, generate_events, generate_stock
from promise_gen.validate import validate_structure

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
KINDS = ["dc"] * 4 + ["store"] * 3 + ["seller"] * 3


@pytest.fixture(scope="module")
def world():
    cat = generate_catalog(20_000, n_sellers=3, seed=1)
    stock = generate_stock(cat, KINDS, "S", seed=1)
    return cat, stock


def test_catalog_shape_and_ranges(world):
    cat, _ = world
    assert len(cat) == 20_000
    assert cat.weight.min() >= 20 and cat.weight.max() <= 80_000
    assert min(cat.length.min(), cat.width.min(), cat.height.min()) >= 1
    assert abs(cat.popularity.sum() - 1) < 1e-9
    assert 0.15 < (cat.owner >= 0).mean() < 0.25


def test_variants_share_weight_and_dimensions(world):
    cat, _ = world
    for col in (cat.weight, cat.length, cat.width, cat.height):
        first = {}
        for p, v in zip(cat.product, col):
            assert first.setdefault(p, v) == v


def test_stock_rules(world):
    cat, stock = world
    kinds = np.array(KINDS)
    loc_kind = kinds[stock.location]
    marketplace = cat.owner[stock.sku] >= 0
    assert (loc_kind[marketplace] == "seller").all()
    assert (loc_kind[~marketplace] != "seller").all()
    sellers = np.flatnonzero(kinds == "seller")
    assert (stock.location[marketplace] == sellers[cat.owner[stock.sku[marketplace]]]).all()
    assert abs((1 - len(np.unique(stock.sku)) / len(cat)) - NO_STOCK) < 0.01
    assert (stock.available >= 0).all() and (stock.available == 0).any()
    assert all((stock.location == s).sum() == 2000 for s in np.flatnonzero(kinds == "store"))
    # Popular SKUs are in more DCs than the long tail.
    dc_rows = kinds[stock.location] == "dc"
    per_sku = np.bincount(stock.sku[dc_rows], minlength=len(cat))
    top = np.argsort(-cat.popularity)[:200]
    fp = np.flatnonzero((cat.owner < 0) & (per_sku > 0))
    assert per_sku[np.intersect1d(top, fp)].mean() > per_sku[fp].mean()


def test_events_replay_to_consistent_values(world):
    cat, stock = world
    ev = generate_events(cat, stock, 5000, datetime.fromisoformat("2027-03-08T10:00:00-03:00"), seed=1)
    assert (np.diff(ev.ts.astype("int64")) >= 0).all()
    current = stock.available.copy()
    for r, v in zip(ev.row, ev.available):
        if current[r] == 0:
            assert v > 0  # restock
        else:
            assert v < current[r]  # sale or sell-out
        current[r] = v


def test_structure_check_finds_overlapping_rows(tmp_path):
    pq.write_table(pa.table({"sku": ["a"], "location": ["x"]}), tmp_path / "stock.parquet")
    pq.write_table(
        pa.table({"ts": pa.array([0], pa.timestamp("ms", tz="UTC")), "sku": ["a"], "location": ["x"], "available": [1]}),
        tmp_path / "stock_events.parquet",
    )
    rows = {"service": ["s", "s", "s"], "origin": ["o", "o", "o"], "key_start": [0, 0, 50], "key_end": [99, 99, 150],
            "weight_min": [0, 1000, 0], "weight_max": [1000, 5000, 1000], "price": [1, 2, 3], "transit_days": [1, 1, 1]}
    pq.write_table(pa.table(rows), tmp_path / "rate_rows.parquet")
    assert validate_structure(tmp_path)["problems"] == ["1 overlapping rate rows"]


@pytest.mark.skipif(not (RAW / "municipios.csv").exists() and not os.environ.get("DP_DOWNLOAD"),
                    reason="needs the source data")
def test_scale_s_round_trip_and_determinism(tmp_path):
    from promise_gen.validate import validate
    from promise_gen.write import write_dataset

    a = write_dataset(RAW, tmp_path / "a", "S", 3)
    b = write_dataset(RAW, tmp_path / "b", "S", 3)
    assert a["files"] == b["files"]
    report = validate(tmp_path / "a", RAW, samples=200, seed=3)
    assert report["problems"] == [] and report["deliverable"] > 0.95
    counts = json.loads((tmp_path / "a" / "manifest.json").read_text())["counts"]
    assert counts["skus"] == 10_000 and counts["shipments"] > 90_000
    assert (tmp_path / "a" / "history_truth.parquet").exists()
    assert report["categories"]["skus_max"] == 200 and counts["categories"] == report["categories"]["categories"]

    from promise_ref.parquet import load_categories

    by_cat = load_categories(tmp_path / "a")
    assert sum(map(len, by_cat.values())) == 10_000
    rel = dict(zip(*pq.read_table(tmp_path / "a" / "skus.parquet", columns=["id", "relevance"]).to_pydict().values()))
    assert all(rel[a] > rel[b] for skus in by_cat.values() for a, b in zip(skus, skus[1:]))
