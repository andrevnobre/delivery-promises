"""Phase 7 (docs/geo-protocol.md): golden/geo through the interface, and geo workloads
against the full oracle."""

import json
import os
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from promise_harness.check import check_golden
from promise_harness.golden import GOLDEN, golden_geo_checks, write_golden_dataset

from .test_check import start

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
needs_sources = pytest.mark.skipif(
    not (RAW / "municipios.csv").exists() and not os.environ.get("DP_DOWNLOAD"), reason="needs the source data"
)


@pytest.fixture(scope="module")
def golden_geo(tmp_path_factory):
    d = tmp_path_factory.mktemp("golden-geo")
    write_golden_dataset(d, GOLDEN / "geo")
    return d


def test_golden_geo_through_the_interface(golden_geo):
    srv, url = start(golden_geo)
    try:
        r = check_golden(url, golden_geo_checks())
    finally:
        srv.shutdown()
    assert r.checked == 2 + 14 + 1 + 2, r.checked
    assert r.passed, json.dumps(r.failed, indent=2)


def test_golden_geo_catches_a_candidate_ignoring_points(golden_geo):
    def tamper(query, out):  # what a candidate without drawn areas would answer, roughly
        for it in out["page"]:
            it["methods"].pop("same_day", None)
        return out

    srv, url = start(golden_geo, tamper)
    try:
        r = check_golden(url, golden_geo_checks())
    finally:
        srv.shutdown()
    assert not r.passed and len(r.failed) >= 8


@pytest.fixture(scope="module")
def small_geo(tmp_path_factory):
    from promise_gen.write import add_geo, write_dataset
    from promise_harness.expected import write_expected
    from promise_harness.workload import write_workloads

    root = tmp_path_factory.mktemp("sg")
    write_dataset(RAW, root / "data", "S", 5)
    add_geo(RAW, root / "data")
    write_workloads(root / "data", RAW, root / "w", geo=True)
    write_expected(root / "data", root / "w", geo=True)
    return root


@needs_sources
def test_geo_expected_matches_the_slow_oracle(small_geo):
    from promise_ref.drawn import Point
    from promise_ref.model import Method
    from promise_ref.oracle import listing
    from promise_ref.parquet import load_categories, load_parquet

    from promise_harness.expected import result_json as listing_json

    ds = load_parquet(small_geo / "data", with_geo=True)
    cats = load_categories(small_geo / "data")
    expected = {e["id"]: e for e in map(json.loads, (small_geo / "w" / "expected.jsonl").read_text().splitlines())}
    drawn = 0
    for line in (small_geo / "w" / "correctness.jsonl").read_text().splitlines()[:150]:
        c = json.loads(line)
        q = c["query"]
        r = listing(ds, cats[q["category"]], q["postal_code"], datetime.fromisoformat(q["now"]),
                    max_tier=q.get("max_tier"), methods=[Method(m) for m in q["methods"]] if "methods" in q else None,
                    sort=q["sort"], offset=q["offset"], limit=q["limit"], point=Point(q["point"]["lat"], q["point"]["lng"]))
        assert listing_json(r) == expected[c["id"]]["body"]
        drawn += '"same_day"' in json.dumps(expected[c["id"]]["body"])
    assert drawn > 0


@needs_sources
def test_area_probes_agree_with_the_full_oracle(small_geo):
    """Replay area events up to each area probe's event and ask the ordinary oracle."""
    from promise_ref.drawn import Point, Polygon
    from promise_ref.oracle import listing
    from promise_ref.parquet import load_categories, load_parquet

    ds = load_parquet(small_geo / "data", with_geo=True)
    cats = load_categories(small_geo / "data")
    events = pq.read_table(small_geo / "data" / "geo_area_events.parquet").to_pylist()
    probes = [json.loads(l) for l in (small_geo / "w" / "w2-probes.jsonl").read_text().splitlines()]
    area = [p for p in probes if p.get("kind") == "area"]
    assert len(area) == 20
    stock_ev = pq.read_table(small_geo / "data" / "geo_stock_events.parquet").to_pylist()
    main_ev = pq.read_table(small_geo / "data" / "stock_events.parquet").to_pylist()
    all_stock = sorted(main_ev + stock_ev, key=lambda e: e["ts"])
    shapes, stock = dict(ds.drawn_areas), dict(ds.stock)
    for p in area:
        ds.drawn_areas.clear()
        ds.drawn_areas.update(shapes)
        ds.stock.clear()
        ds.stock.update(stock)
        e = events[p["event"]]
        for prior in events[: p["event"]]:
            ds.drawn_areas[prior["area"]] = Polygon(tuple(prior["lat"]), tuple(prior["lng"]))
        for s in all_stock:  # the SKU's stock events from before the area event (none nearby: probes are quiet)
            if s["sku"] == p["sku"] and s["ts"] < e["ts"]:
                ds.stock[(s["sku"], s["location"])] = s["available"]
        q = p["query"]
        args = dict(sort=q["sort"], offset=q["offset"], limit=q["limit"], point=Point(q["point"]["lat"], q["point"]["lng"]))
        before = listing(ds, cats[q["category"]], q["postal_code"], datetime.fromisoformat(q["now"]), **args)
        ds.drawn_areas[e["area"]] = Polygon(tuple(e["lat"]), tuple(e["lng"]))
        after = listing(ds, cats[q["category"]], q["postal_code"], datetime.fromisoformat(q["now"]), **args)
        b, a = (next(i for i in r.page if i.sku == p["sku"]) for r in (before, after))
        assert b.best_tier == p["before"]["best_tier"] and a.best_tier == p["after"]["best_tier"]
        assert (b.best_tier == 0) != (a.best_tier == 0)
