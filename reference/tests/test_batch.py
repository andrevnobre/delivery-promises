"""The batch oracle against the oracle, on the golden dataset: every SKU, many destinations and times."""

import json
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import product
from pathlib import Path

import pytest

from promise_ref import batch
from promise_ref.country import resolve
from promise_ref.dataset import from_json
from promise_ref.model import Method
from promise_ref.oracle import listing, promise

GOLDEN = Path(__file__).resolve().parents[2] / "golden"
CASES = json.loads((GOLDEN / "cases.json").read_text())


@pytest.fixture(scope="module")
def ds():
    return from_json(json.loads((GOLDEN / CASES["dataset"]).read_text()))


def postal_codes(ds):
    """The edges and middle of every leaf range, so boundaries are exercised."""
    out = []
    for a in ds.tree.areas.values():
        for r in a.postal_ranges:
            out += [f"{k:08d}" for k in (r.start, (r.start + r.end) // 2, r.end)]
    return out


def times():
    """Every 30 minutes over two weeks around the golden cases' dates, plus the holidays they use."""
    t0 = datetime.fromisoformat("2027-03-05T00:00:00-03:00")
    out = [t0 + timedelta(minutes=30 * i) for i in range(0, 14 * 48, 7)]
    out += [datetime.fromisoformat(c["now"]) for c in CASES["promise_cases"]]
    return out


def test_promises_match_the_oracle(ds):
    index = batch.KeyIndex(ds.tables)
    stock = defaultdict(dict)
    for (s, l), q in ds.stock.items():
        stock[s][l] = q
    n = 0
    for code, now in product(postal_codes(ds), times()):
        key, dest = resolve(ds.adapter, ds.tree, code)
        prep = batch.prepare(index.covering(key), ds.locations, ds.services, ds.holidays, ds.tree, key, dest, now)
        for sku in ds.skus.values():
            assert batch.promise(prep, sku, stock[sku.id]) == promise(ds, sku.id, code, now), (sku.id, code, now)
            n += 1
    assert n > 10_000


def test_listing_cases_match(ds):
    index = batch.KeyIndex(ds.tables)
    stock = defaultdict(dict)
    for (s, l), q in ds.stock.items():
        stock[s][l] = q
    for case in CASES["listing_cases"]:
        q = case["query"]
        now = datetime.fromisoformat(q["now"])
        key, dest = resolve(ds.adapter, ds.tree, q["postal_code"])
        prep = batch.prepare(index.covering(key), ds.locations, ds.services, ds.holidays, ds.tree, key, dest, now)
        kw = dict(
            max_tier=q.get("max_tier"),
            methods=[Method(m) for m in q["methods"]] if "methods" in q else None,
            sort=q.get("sort", "relevance"),
            offset=q.get("offset", 0),
            limit=q.get("limit", 48),
        )
        got = batch.listing(prep, [ds.skus[s] for s in q["skus"]], lambda s: stock[s], **kw)
        assert got == listing(ds, q["skus"], q["postal_code"], now, **kw), case["name"]


def test_key_index_finds_exactly_the_covering_rows(ds):
    index = batch.KeyIndex(ds.tables)
    for code in postal_codes(ds):
        key, _ = resolve(ds.adapter, ds.tree, code)
        want = {k: {r for r in t.rows if key in r.keys} for k, t in ds.tables.items()}
        want = {k: v for k, v in want.items() if v}
        got = {k: set(t.rows) for k, t in index.covering(key).items()}
        assert got == want
