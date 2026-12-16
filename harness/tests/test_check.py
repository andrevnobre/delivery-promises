import json
import os
import threading
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from promise_harness.check import Client, check_golden, check_sample, compare, diff, judge_probe, sku_item
from promise_harness.golden import golden_checks, write_golden_dataset
from promise_harness.oracle_server import serve

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
needs_sources = pytest.mark.skipif(
    not (RAW / "municipios.csv").exists() and not os.environ.get("DP_DOWNLOAD"), reason="needs the source data"
)


def test_diff_names_every_field():
    a = {"total": 3, "tier_counts": [1, 2], "page": [{"sku": "a", "methods": {"express": {"tier": 1, "price": 10}}}]}
    b = {"total": 3, "tier_counts": [1, 3], "page": [{"sku": "a", "methods": {"express": {"tier": 1, "price": 11}}}, {"sku": "b"}]}
    assert diff(a, b) == [
        "page[0].methods.express.price: expected 10, got 11",
        'page[1]: unexpected {"sku": "b"}',
        "page: length 2, expected 1",
        "tier_counts[1]: expected 2, got 3",
    ]
    assert diff(a, a) == []
    assert diff({"best_tier": None}, {"best_tier": 0}) == ["best_tier: expected null, got 0"]


def test_compare_status_and_item():
    assert compare({"status": 400, "body": {"error": "x"}}, 200, {})[0].startswith("status: expected 400, got 200")
    item = {"sku": "a", "best_tier": 1, "methods": {}}
    assert compare({"status": 200, "item": item}, 200, {"page": [item, {"sku": "b"}]}) == []
    assert compare({"status": 200, "item": item}, 200, {"page": []}) == ["page: a appears 0 times, expected once"]


def test_judge_probe():
    b, a = {"tier": 1}, {"tier": 3}
    pick = lambda x: x
    v = judge_probe([(10.0, b), (10.5, b), (11.2, a), (12.0, a)], b, a, sent=10.0, item_of=pick)
    assert v.lag_s == pytest.approx(1.2) and v.wrong == []
    v = judge_probe([(10.0, b), (11.0, a), (12.0, b)], b, a, sent=10.0, item_of=pick)
    assert len(v.wrong) == 1 and "changed back" in v.wrong[0]
    v = judge_probe([(10.0, {"tier": 2}), (11.0, b)], b, a, sent=10.0, item_of=pick)
    assert v.lag_s is None and "neither" in v.wrong[0]


def start(data: Path, tamper=None):
    srv = serve(data, "127.0.0.1:0", tamper)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture(scope="module")
def golden(tmp_path_factory):
    d = tmp_path_factory.mktemp("golden")
    write_golden_dataset(d)
    return d


def test_golden_cases_pass_through_the_interface(golden):
    srv, url = start(golden)
    try:
        r = check_golden(url, golden_checks())
    finally:
        srv.shutdown()
    assert r.checked == 7 + 22 + 3, r.checked
    assert r.passed, json.dumps(r.failed, indent=2)


def test_golden_cases_as_search_queries(golden):
    srv, url = start(golden)
    try:
        r = check_golden(url, golden_checks(search=True))
    finally:
        srv.shutdown()
    assert r.checked == 7 + 22 + 3, r.checked
    assert r.passed, json.dumps(r.failed, indent=2)


def test_tampered_answer_fails_with_a_readable_diff(golden):
    def tamper(query, out):
        if out["page"] and out["page"][0]["methods"]:
            m = next(iter(out["page"][0]["methods"]))
            out["page"][0]["methods"][m]["price"] += 10
        return out

    srv, url = start(golden, tamper)
    try:
        r = check_golden(url, golden_checks())
    finally:
        srv.shutdown()
    assert not r.passed
    assert any(".price: expected" in line for f in r.failed for line in f["diff"])


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    from promise_gen.write import write_dataset
    from promise_harness.expected import write_expected
    from promise_harness.workload import write_workloads

    root = tmp_path_factory.mktemp("s")
    write_dataset(RAW, root / "data", "S", 5)
    write_workloads(root / "data", RAW, root / "w")
    write_expected(root / "data", root / "w")
    return root


@needs_sources
def test_expected_matches_the_slow_oracle(small):
    """expected.jsonl (batch oracle) against oracle.listing, straight from the dataset."""
    from promise_ref.model import Method
    from promise_ref.oracle import listing
    from promise_ref.parquet import load_categories, load_parquet
    from promise_harness.expected import result_json

    ds = load_parquet(small / "data")
    cats = load_categories(small / "data")
    queries = [json.loads(l) for l in (small / "w" / "correctness.jsonl").read_text().splitlines()]
    expected = {e["id"]: e for e in map(json.loads, (small / "w" / "expected.jsonl").read_text().splitlines())}
    for c in queries[:150]:
        q = c["query"]
        r = listing(
            ds, cats[q["category"]], q["postal_code"], datetime.fromisoformat(q["now"]),
            max_tier=q.get("max_tier"), methods=[Method(m) for m in q["methods"]] if "methods" in q else None,
            sort=q["sort"], offset=q["offset"], limit=q["limit"],
        )
        assert expected[c["id"]]["body"] == result_json(r), c["id"]


@needs_sources
def test_search_listing_matches_the_slow_oracle(small):
    """A search listing (Phase 6) through Expectations against oracle.listing on the token's SKUs."""
    import random

    from promise_ref.model import Method
    from promise_ref.oracle import listing
    from promise_ref.parquet import load_parquet, load_search
    from promise_harness.expected import Expectations, result_json

    ds = load_parquet(small / "data")
    search = load_search(small / "data")
    ex = Expectations(small / "data")
    rng = random.Random(5)
    tokens = sorted(search)
    queries = [json.loads(l)["query"] for l in (small / "w" / "correctness.jsonl").read_text().splitlines()]
    for q in queries[:60]:
        token = rng.choice(tokens)
        q = {k: v for k, v in q.items() if k != "category"} | {"search": token}
        r = listing(
            ds, search[token], q["postal_code"], datetime.fromisoformat(q["now"]),
            max_tier=q.get("max_tier"), methods=[Method(m) for m in q["methods"]] if "methods" in q else None,
            sort=q["sort"], offset=q["offset"], limit=q["limit"],
        )
        assert ex.answer(q) == {"status": 200, "body": result_json(r)}, q
    assert ex.answer({"search": "q-99999999", "postal_code": "01310100", "now": "2027-03-08T10:00:00-03:00"})["body"] == {"error": "unknown_query"}
    both = {"search": tokens[0], "category": "c-00000000", "postal_code": "01310100", "now": "2027-03-08T10:00:00-03:00"}
    assert ex.answer(both)["body"] == {"error": "bad_request"}


@needs_sources
def test_correctness_sample_passes_against_the_oracle_candidate(small):
    srv, url = start(small / "data")
    try:
        r = check_sample(url, small / "w")
    finally:
        srv.shutdown()
    assert r.checked == 500 and r.passed, json.dumps(r.failed[:3], indent=2)


@needs_sources
def test_w2_and_w3_through_the_interface(small):
    """Replay W2 batches and submit W3 tables over HTTP; probes see `before`, then `after`."""
    srv, url = start(small / "data")
    c = Client(url)
    try:
        probes = [json.loads(l) for l in (small / "w" / "w2-probes.jsonl").read_text().splitlines()]
        batches = [l.split("\t", 1) for l in (small / "w" / "w2-events.tsv").read_text().splitlines()]
        it = iter(batches)
        for p in probes[:10]:
            for at, body in it:
                if int(at) == p["sent_us"]:
                    break  # the probe's batch is next: stop before sending it
                assert c.request("POST", "/stock-events", json.loads(body))[0] == 202
            ans = [(0.0, c.listing(p["query"])[1])]
            assert c.request("POST", "/stock-events", json.loads(body))[0] == 202
            ans.append((1.0, c.listing(p["query"])[1]))
            v = judge_probe(ans, p["before"], p["after"], sent=0.5, item_of=sku_item(p["sku"]))
            assert v.wrong == [] and v.lag_s == pytest.approx(0.5), (p, v)
    finally:
        c.close()
        srv.shutdown()

    srv, url = start(small / "data")  # W3 starts from a fresh candidate
    c = Client(url)
    try:
        probes = [json.loads(l) for l in (small / "w" / "w3-probes.jsonl").read_text().splitlines()]
        assert all(c.listing(p["query"])[1]["page"] == p["before"] for p in probes)
        path = str((small / "w" / "w3-post.parquet").resolve())
        assert c.request("POST", "/rate-tables", {"service": "post", "path": path})[0] == 202
        assert all(c.listing(p["query"])[1]["page"] == p["after"] for p in probes)
        assert c.request("POST", "/rate-tables", {"service": "nope", "path": path}) == (400, {"error": "unknown_service"})
        assert c.request("POST", "/stock-events", {"events": [{"sku": "x", "location": "dc-000", "available": 1}]})[1] == {"error": "unknown_sku"}
    finally:
        c.close()
        srv.shutdown()


@needs_sources
def test_search_workloads(small, tmp_path):
    """Phase 6: listings name tokens; a W2 probe's SKU is on its query's page; W3 'before' is right."""
    from promise_harness.expected import Expectations
    from promise_harness.workload import write_workloads

    doc = write_workloads(small / "data", RAW, tmp_path, search=True)
    assert doc["listing"] == "search"
    queries = [json.loads(l)["query"] for l in (tmp_path / "correctness.jsonl").read_text().splitlines()]
    assert all("search" in q and "category" not in q for q in queries)
    ex = Expectations(small / "data")
    for p in map(json.loads, (tmp_path / "w2-probes.jsonl").read_text().splitlines()):
        assert any(i["sku"] == p["sku"] for i in ex.listing(p["query"])["page"]), p["query"]
    for p in map(json.loads, (tmp_path / "w3-probes.jsonl").read_text().splitlines()):
        assert ex.listing(p["query"])["page"] == p["before"]
