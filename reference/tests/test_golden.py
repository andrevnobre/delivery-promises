"""Runs golden/cases.json against the oracle. Candidates in other languages run the same file."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from promise_ref.country import UnknownPostalCode
from promise_ref.dataset import from_json
from promise_ref.model import Method
from promise_ref.oracle import DuplicateSku, UnknownSku, listing, promise
from promise_ref.postal import InvalidPostalCode

GOLDEN = Path(__file__).resolve().parents[2] / "golden"
CASES = json.loads((GOLDEN / "cases.json").read_text())
ERRORS = {
    "unknown_postal_code": UnknownPostalCode,
    "invalid_postal_code": InvalidPostalCode,
    "unknown_sku": UnknownSku,
    "duplicate_sku": DuplicateSku,
}


@pytest.fixture(scope="module")
def ds():
    return from_json(json.loads((GOLDEN / CASES["dataset"]).read_text()))


def promise_as_json(p) -> dict:
    return {
        "best_tier": p.best_tier(),
        "methods": {
            m.value: {"date": mp.date.isoformat(), "tier": mp.tier, "price": mp.price, "location": mp.location, "service": mp.service}
            for m, mp in p.methods.items()
        },
    }


def run_listing(ds, q: dict):
    return listing(
        ds,
        q["skus"],
        q["postal_code"],
        datetime.fromisoformat(q["now"]),
        max_tier=q.get("max_tier"),
        methods=[Method(m) for m in q["methods"]] if "methods" in q else None,
        sort=q.get("sort", "relevance"),
        offset=q.get("offset", 0),
        limit=q.get("limit", 48),
    )


def listing_as_json(r) -> dict:
    return {
        "total": r.total,
        "tier_counts": r.tier_counts,
        "page": [
            {"sku": it.sku, "best_tier": it.best_tier, "methods": {m.value: {"tier": mp.tier, "price": mp.price} for m, mp in it.methods.items()}}
            for it in r.page
        ],
    }


@pytest.mark.parametrize("case", CASES["promise_cases"], ids=lambda c: c["name"])
def test_promise(ds, case):
    p = promise(ds, case["sku"], case["postal_code"], datetime.fromisoformat(case["now"]))
    assert promise_as_json(p) == case["expect"], case["why"]


@pytest.mark.parametrize("case", CASES["listing_cases"], ids=lambda c: c["name"])
def test_listing(ds, case):
    assert listing_as_json(run_listing(ds, case["query"])) == case["expect"], case["why"]


@pytest.mark.parametrize("case", CASES["error_cases"], ids=lambda c: c["name"])
def test_errors(ds, case):
    with pytest.raises(ERRORS[case["error"]]):
        if case["kind"] == "promise":
            promise(ds, case["sku"], case["postal_code"], datetime.fromisoformat(case["now"]))
        else:
            run_listing(ds, case["query"])


def test_overlapping_rows_are_rejected():
    from promise_ref.dataset import InvalidDataset

    doc = json.loads((GOLDEN / CASES["dataset"]).read_text())
    rows = doc["rate_tables"][0]["rows"]
    rows.append({**rows[0], "from": "05000000", "to": "05000000", "weight_min": 500, "weight_max": 700})
    with pytest.raises(InvalidDataset, match="overlap"):
        from_json(doc)
    # Same keys, touching weight bands: fine.
    rows[-1] = {**rows[0], "weight_min": 5000, "weight_max": 9000}
    from_json(doc)
