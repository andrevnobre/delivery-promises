import json
import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest

from promise_harness.workload import PAGE, RUN_US, World, clock, poisson_schedule, write_workloads

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
needs_sources = pytest.mark.skipif(
    not (RAW / "municipios.csv").exists() and not os.environ.get("DP_DOWNLOAD"), reason="needs the source data"
)


def test_clock_covers_one_day_per_run():
    assert clock(0) == "2027-03-08T08:00:00-03:00"
    assert clock(RUN_US // 2) == "2027-03-08T20:00:00-03:00"
    assert clock(RUN_US) == "2027-03-09T08:00:00-03:00"


def test_poisson_schedule_rate():
    at = poisson_schedule(np.random.default_rng(1), 100, 360_000_000)
    assert abs(len(at) - 36_000) < 600 and (np.diff(at) >= 0).all() and at[-1] < 360_000_000


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    from promise_gen.write import write_dataset

    root = tmp_path_factory.mktemp("w")
    write_dataset(RAW, root / "data", "S", 3)
    a = write_workloads(root / "data", RAW, root / "a")
    b = write_workloads(root / "data", RAW, root / "b")
    return root, a, b


@needs_sources
def test_deterministic(generated):
    _, a, b = generated
    assert a["files"] == b["files"]


@needs_sources
def test_query_mix(generated):
    root, _, _ = generated
    world = World.load(root / "data", RAW)
    qs = world.queries(np.random.default_rng(0), 20_000)
    none = np.mean([("max_tier" not in q) and ("methods" not in q) for q in qs])
    both = np.mean([("max_tier" in q) and ("methods" in q) for q in qs])
    assert abs(none - 0.65) < 0.02 and abs(both - 0.05) < 0.01
    assert abs(np.mean([q["sort"] == "fastest" for q in qs]) - 0.15) < 0.01
    assert abs(np.mean([q["offset"] == 0 for q in qs]) - 0.80) < 0.01
    assert all(q["offset"] % PAGE == 0 and q["offset"] < 20 * PAGE for q in qs)
    leaves = {a for a in pq.read_table(root / "data" / "area_ranges.parquet")["area"].to_pylist()}
    assert len(leaves) > 1000


@needs_sources
def test_probes_agree_with_the_full_oracle(generated):
    """Replay the stock up to each W2 probe's event and ask the ordinary oracle."""
    from promise_ref.oracle import listing
    from promise_ref.parquet import load_categories, load_parquet

    root, _, _ = generated
    ds = load_parquet(root / "data")
    cats = load_categories(root / "data")
    ev = pq.read_table(root / "data" / "stock_events.parquet").to_pydict()
    probes = [json.loads(l) for l in (root / "a" / "w2-probes.jsonl").read_text().splitlines()]
    assert len(probes) == 50
    applied = 0
    for p in probes:
        while applied < p["event"]:
            ds.stock[(ev["sku"][applied], ev["location"][applied])] = ev["available"][applied]
            applied += 1
        q = p["query"]
        args = dict(sort=q["sort"], offset=q["offset"], limit=q["limit"])
        before = listing(ds, cats[q["category"]], q["postal_code"], datetime.fromisoformat(q["now"]), **args)
        ds.stock[(ev["sku"][applied], ev["location"][applied])] = ev["available"][applied]
        applied += 1
        after = listing(ds, cats[q["category"]], q["postal_code"], datetime.fromisoformat(q["now"]), **args)
        b, a = (next(i for i in r.page if i.sku == p["sku"]) for r in (before, after))
        assert b.best_tier == p["before"]["best_tier"] and a.best_tier == p["after"]["best_tier"]
        assert {m.value: {"tier": x.tier, "price": x.price} for m, x in a.methods.items()} == p["after"]["methods"]

    w3 = [json.loads(l) for l in (root / "a" / "w3-probes.jsonl").read_text().splitlines()]
    assert w3 and all(p["before"] != p["after"] for p in w3)


@needs_sources
def test_local_oracle_matches_full_oracle(generated):
    import random
    from datetime import timedelta

    from promise_ref.local import LocalOracle
    from promise_ref.oracle import promise
    from promise_ref.parquet import load_parquet

    root, _, _ = generated
    ds = load_parquet(root / "data")
    lo = LocalOracle(root / "data")
    rng = random.Random(4)
    leaves = [a for a in ds.tree.areas.values() if a.postal_ranges]
    skus = sorted(ds.skus)
    start = datetime.fromisoformat("2027-03-08T08:00:00-03:00")
    for _ in range(100):
        r = rng.choice(rng.choice(leaves).postal_ranges)
        code = f"{rng.randint(r.start, r.end):08d}"
        now = start + timedelta(minutes=rng.randrange(1440))
        some = rng.sample(skus, 5)
        got = lo.promises(lo.where(code), some, now)
        assert all(got[s] == promise(ds, s, code, now) for s in some)
