import json
import math

from promise_harness.measure import pct
from promise_harness.runner import GATES, gate_verdicts, median_min_max, report, summary_markdown


def test_pct_is_nearest_rank_and_keeps_infinity():
    assert pct([1, 2, 3, 4], 50) == 2 and pct([1, 2, 3, 4], 99) == 4
    assert pct([0.1] * 99 + [math.inf], 99) == 0.1
    assert pct([0.1] * 98 + [math.inf] * 2, 99) == math.inf
    assert pct([], 50) is None


def test_median_min_max():
    assert median_min_max([3, None, 1, 2]) == {"median": 2, "min": 1, "max": 3, "missing": 1}


def summary(p99=40.0, mem=5.0, fresh=4.0, prop=100.0, wrong=0, failed=0):
    return {
        "candidate": "x", "scale": "M", "seed": 42, "quick": False, "results": "r",
        "p99_at_100_ms": p99, "memory_gb": mem, "throughput": 200, "verdict": "pass",
        "correctness": {"checked": 5000, "failed": failed}, "golden": {"checked": 32, "failed": 0},
        "w2": {"freshness_p99_s": median_min_max([fresh]), "freshness_p50_s": median_min_max([1.0]),
               "freshness_max_s": median_min_max([fresh]), "wrong": wrong, "bad_posts": 0, "unseen": 0},
        "w3": {"propagation_s": median_min_max([prop]), "w1_p99_during_ms": median_min_max([60.0]),
               "w1_p99_before_ms": median_min_max([40.0]), "wrong": 0, "unseen": 0},
    }


def test_gates():
    assert all(g["pass"] for g in gate_verdicts(summary(), GATES["M"]).values())
    assert not gate_verdicts(summary(p99=51), GATES["M"])["p99 at 100 req/s"]["pass"]
    assert gate_verdicts(summary(p99=51), GATES["L"])["p99 at 100 req/s"]["pass"]
    assert not gate_verdicts(summary(fresh=math.inf), GATES["M"])["freshness p99"]["pass"]
    assert not gate_verdicts(summary(wrong=1), GATES["M"])["freshness p99"]["pass"]
    assert not gate_verdicts(summary(prop=None), GATES["M"])["rate change propagation"]["pass"]
    assert not gate_verdicts(summary(failed=1), GATES["M"])["correctness"]["pass"]


def test_report_takes_the_latest_full_run(tmp_path):
    for stamp, thr, quick in (("20270101T000000Z", 100, False), ("20270102T000000Z", 400, False), ("20270103T000000Z", 800, True)):
        d = tmp_path / "c-go" / "M-42" / stamp
        d.mkdir(parents=True)
        (d / "summary.json").write_text(json.dumps(summary() | {"candidate": "c-go", "throughput": thr, "quick": quick}))
    table = report(tmp_path)
    assert "| c-go | M-42 | pass | 400 |" in table and "20270102T000000Z" in table


def test_summary_markdown_mentions_failures():
    s = summary(p99=80)
    s["gates"] = gate_verdicts(s, GATES["M"])
    md = summary_markdown(s)
    assert "| p99 at 100 req/s | 80 ms | 50 ms | **fail** |" in md
