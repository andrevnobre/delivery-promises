"""The promise table against the oracle on the golden dataset."""

import json
from datetime import datetime, timedelta
from itertools import product
from pathlib import Path

import pytest

from promise_ref.country import resolve
from promise_ref.dataset import from_json
from promise_ref.oracle import promise
from promise_ref.table import PromiseTable, start_day

GOLDEN = Path(__file__).resolve().parents[2] / "golden"
CASES = json.loads((GOLDEN / "cases.json").read_text())


@pytest.fixture(scope="module")
def ds():
    return from_json(json.loads((GOLDEN / CASES["dataset"]).read_text()))


def test_table_matches_the_oracle(ds):
    table = PromiseTable.build(ds)
    codes = [f"{k:08d}" for a in ds.tree.areas.values() for r in a.postal_ranges for k in (r.start, (r.start + r.end) // 2, r.end)]
    t0 = datetime.fromisoformat("2027-03-05T00:00:00-03:00")
    times = [t0 + timedelta(minutes=30 * i) for i in range(0, 14 * 48, 5)]
    times += [datetime.fromisoformat(c["now"]) for c in CASES["promise_cases"]]
    n = 0
    for code, now in product(codes, times):
        key, _ = resolve(ds.adapter, ds.tree, code)
        for sku in ds.skus:
            assert table.promise(sku, key, now) == promise(ds, sku, code, now), (sku, code, now)
            n += 1
    assert n > 10_000


def test_start_day_changes_at_cutoff_and_midnight(ds):
    loc = next(l for l in ds.locations.values() if l.id == "dc-sp")
    before = datetime.fromisoformat(f"2027-03-08T{(loc.cutoff.hour - 1):02d}:59:00-03:00")
    at = datetime.fromisoformat(f"2027-03-08T{loc.cutoff.hour:02d}:{loc.cutoff.minute:02d}:00-03:00")
    assert start_day(loc, before, ds).isoformat() == "2027-03-08"
    assert start_day(loc, at, ds).isoformat() == "2027-03-09"


def test_sizes(ds):
    s = PromiseTable.build(ds).sizes()
    assert s["zones"] > 0 and s["weight_classes"] > 0 and s["E_cells"] > 0
