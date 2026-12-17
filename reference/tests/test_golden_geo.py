"""Runs golden/geo/cases.json (Phase 7, drawn areas) against the oracle and the batch oracle."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from promise_ref import batch
from promise_ref.country import resolve
from promise_ref.dataset import from_json
from promise_ref.drawn import Point, Polygon
from promise_ref.model import Method
from promise_ref.oracle import InvalidPoint, listing, promise

from .test_golden import listing_as_json, promise_as_json

GOLDEN = Path(__file__).resolve().parents[2] / "golden" / "geo"
CASES = json.loads((GOLDEN / "cases.json").read_text())
DOC = json.loads((GOLDEN / CASES["dataset"]).read_text())


def dataset_for(case: dict):
    ds = from_json(DOC)
    for e in case.get("area_events", []):
        ds.replace_area(e["area"], Polygon(tuple(e["lat"]), tuple(e["lng"])))
    return ds


def point(q: dict) -> Point | None:
    return Point(q["point"]["lat"], q["point"]["lng"]) if "point" in q else None


def run_listing(ds, q: dict):
    return listing(
        ds, q["skus"], q["postal_code"], datetime.fromisoformat(q["now"]),
        max_tier=q.get("max_tier"),
        methods=[Method(m) for m in q["methods"]] if "methods" in q else None,
        sort=q.get("sort", "relevance"), offset=q.get("offset", 0), limit=q.get("limit", 48),
        point=point(q),
    )


@pytest.mark.parametrize("case", CASES["promise_cases"], ids=lambda c: c["name"])
def test_promise(case):
    ds = dataset_for(case)
    p = promise(ds, case["sku"], case["postal_code"], datetime.fromisoformat(case["now"]), point(case))
    assert promise_as_json(p) == case["expect"], case["why"]


@pytest.mark.parametrize("case", CASES["promise_cases"], ids=lambda c: c["name"])
def test_promise_batch(case):
    ds = dataset_for(case)
    now = datetime.fromisoformat(case["now"])
    key, dest = resolve(ds.adapter, ds.tree, case["postal_code"])
    prep = batch.prepare(ds.tables, ds.locations, ds.services, ds.holidays, ds.tree, key, dest, now,
                         point(case), ds.drawn_tables, ds.drawn_areas)
    sku = ds.skus[case["sku"]]
    stock = {l: a for (s, l), a in ds.stock.items() if s == sku.id}
    assert promise_as_json(batch.promise(prep, sku, stock)) == case["expect"], case["why"]


@pytest.mark.parametrize("case", CASES["listing_cases"], ids=lambda c: c["name"])
def test_listing(case):
    assert listing_as_json(run_listing(dataset_for(case), case["query"])) == case["expect"], case["why"]


@pytest.mark.parametrize("case", CASES["error_cases"], ids=lambda c: c["name"])
def test_errors(case):
    assert case["error"] == "invalid_point"
    with pytest.raises(InvalidPoint):
        run_listing(dataset_for(case), case["query"])


def test_cases_catch_broken_rules(monkeypatch):
    """Each rule the cases target, broken on purpose, must make at least one case fail."""
    import promise_ref.oracle as oracle
    from promise_ref import drawn

    def failures() -> int:
        n = 0
        for case in CASES["promise_cases"]:
            ds = dataset_for(case)
            p = oracle.promise(ds, case["sku"], case["postal_code"], datetime.fromisoformat(case["now"]), point(case))
            n += promise_as_json(p) != case["expect"]
        return n

    assert failures() == 0
    real = drawn.contains
    bugs = {
        "boundary is outside": lambda poly, p: real(poly, p) and not any(
            drawn._on_segment(poly.lng[i], poly.lat[i], poly.lng[(i + 1) % len(poly)], poly.lat[(i + 1) % len(poly)], p.lng, p.lat)
            for i in range(len(poly))),
        "bounding box instead of shape": lambda poly, p: poly.bbox()[0] <= p.lat <= poly.bbox()[1] and poly.bbox()[2] <= p.lng <= poly.bbox()[3],
    }
    for name, bug in bugs.items():
        monkeypatch.setattr(oracle, "contains", bug)
        assert failures() > 0, name
    monkeypatch.setattr(oracle, "contains", real)
    monkeypatch.setattr("promise_ref.model.DrawnRow.rank", lambda r: (r.price, r.transit_days, r.area))
    assert failures() > 0, "price before transit"


GENERATED = Path(__file__).resolve().parents[2] / "data" / "generated" / "S-7"


@pytest.mark.skipif(not (GENERATED / "geo_areas.parquet").exists(), reason="needs data/generated/S-7 with geo files")
def test_batch_matches_oracle_on_generated_points():
    """Points from the pool and SKUs stocked at dark stores: batch.prepare + batch.promise
    give exactly the oracle's promise, drawn options included."""
    import random

    import pyarrow.parquet as pq

    from promise_ref.parquet import load_parquet

    ds = load_parquet(GENERATED, with_geo=True)
    pts = pq.read_table(GENERATED / "geo_points.parquet").to_pylist()
    rng = random.Random(1)
    dark = sorted({s for (s, l) in ds.stock if l.startswith("dark-")})
    stock_of: dict[str, dict[str, int]] = {}
    for (s, l), a in ds.stock.items():
        stock_of.setdefault(s, {})[l] = a
    now = datetime.fromisoformat("2027-03-08T10:00:00-03:00")
    drawn_hits = 0
    # Half the points from under some area's bounding box: most of the pool is far from every store.
    boxes = [a.bbox() for a in ds.drawn_areas.values()]
    near = [r for r in pts if any(b[0] <= r["lat"] <= b[1] and b[2] <= r["lng"] <= b[3] for b in boxes)]
    for i in range(80):
        r = rng.choice(near if i % 2 else pts)
        p = Point(r["lat"], r["lng"])
        key, dest = resolve(ds.adapter, ds.tree, r["postal_code"])
        prep = batch.prepare(ds.tables, ds.locations, ds.services, ds.holidays, ds.tree, key, dest, now, p, ds.drawn_tables, ds.drawn_areas)
        for sku_id in rng.sample(dark, 15):
            want = promise(ds, sku_id, r["postal_code"], now, p)
            got = batch.promise(prep, ds.skus[sku_id], stock_of.get(sku_id, {}))
            assert promise_as_json(got) == promise_as_json(want)
            drawn_hits += Method.SAME_DAY in want.methods and want.methods[Method.SAME_DAY].service == "quick"
    assert drawn_hits > 50
