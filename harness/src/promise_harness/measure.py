"""#19: the measurements of protocol section 6 on a running candidate.

- `cold_start` (W4): start → /ready → first correct answer; peak memory meanwhile; index size.
- `run_w1`: one schedule through the load generator, memory sampled over the measured part.
- `run_w2`: stock events on their schedule while W1 runs at 100 req/s; each probe is asked
  every 100 ms, from when every earlier batch has been sent, until the new state shows (and stays), giving the
  freshness lag; `check.judge_probe` flags any wrong answer.
- `run_w3`: new tables for one carrier submitted during W1 at 100 req/s; every probe is
  asked until it shows the new page; propagation = time until the last one does; W1 p99
  inside that window comes from the load generator's per-request log.

`speed` > 1 compresses the W2 event schedule and the W3 submit time for development runs
(background W1 stays at 100 req/s); measurements use 1.
"""

from __future__ import annotations

import csv
import json
import math
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .check import Client, compare, judge_probe, sku_item
from .procs import ROOT, MemorySampler, Running, dir_size

LOADGEN = ROOT / "harness" / "loadgen" / "bin" / "loadgen"
PROBE_EVERY = 0.1  # s
PROBE_TIMEOUT = 30.0  # s after the event, W2
W3_TIMEOUT = 15 * 60.0  # s after submitting, W3 (L gate: 10 min)
CONFIRM = 3  # answers after the first new-state one, to check it stays


def pct(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile; inf counts (a probe that never showed the change)."""
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, max(0, math.ceil(q / 100 * len(s)) - 1))]


def build_loadgen() -> None:
    subprocess.run(["go", "build", "-o", "bin/loadgen", "."], cwd=LOADGEN.parent.parent, check=True)


def loadgen_cmd(url: str, schedule: Path, out: Path, *, speed: float = 1.0, limit: float | None = None,
                warmup: float | None = None, log: Path | None = None) -> list[str]:
    cmd = [str(LOADGEN), "run", "--target", url, "--schedule", str(schedule), "--out", str(out), "--speed", str(speed)]
    if limit:
        cmd += ["--limit", f"{limit}s"]
    if warmup is not None:
        cmd += ["--warmup", f"{warmup}s"]
    if log:
        cmd += ["--log", str(log)]
    return cmd


# -- W4 ----------------------------------------------------------------------------


def cold_start(running: Running, sampler: MemorySampler, workloads: Path | None, timeout: float) -> dict:
    """Time to /ready, then to the first correct answer (the first correctness query)."""
    ready_s = running.wait_ready(timeout)
    first_correct_s = None
    if workloads is not None:
        q = json.loads((workloads / "correctness.jsonl").read_text().splitlines()[0])
        e = json.loads((workloads / "expected.jsonl").read_text().splitlines()[0])
        c = Client(running.url)
        status, body = c.listing(q["query"])
        c.close()
        if compare(e, status, body):
            raise RuntimeError(f"first answer after startup is wrong: {compare(e, status, body)[:3]}")
        first_correct_s = time.time() - running.started
    build = sampler.window(running.started, time.time())
    return {
        "ready_s": round(ready_s, 2),
        "first_correct_s": None if first_correct_s is None else round(first_correct_s, 2),
        "peak_memory_gb": round(max(build, default=0) / 1e9, 3),
        "index_size_gb": round(dir_size(running.work) / 1e9, 3),
    }


# -- W1 ----------------------------------------------------------------------------


def run_w1(running: Running, sampler: MemorySampler, schedule: Path, out: Path, *, speed: float = 1.0,
           limit: float | None = None, warmup: float | None = None) -> dict:
    t0 = time.time()
    subprocess.run(loadgen_cmd(running.url, schedule, out, speed=speed, limit=limit, warmup=warmup), check=True)
    res = json.loads(out.read_text())
    measured_from = res["start_unix_us"] / 1e6 + res["warmup_seconds"]
    res["memory"] = MemorySampler.summary(sampler.window(measured_from, time.time()))
    res["wall_start"] = t0
    out.write_text(json.dumps(res, indent=2) + "\n")
    return res


# -- W2 ----------------------------------------------------------------------------


def run_w2(running: Running, workloads: Path, out_dir: Path, *, speed: float = 1.0) -> dict:
    """`speed` compresses the event schedule only; background W1 always runs at 100 req/s.

    With Phase 7 workloads, area event batches (w2-area-events.tsv, POST /area-events) are
    sent on the same schedule as stock events, and probes marked "kind": "area" measure the
    area change lag, reported apart from stock freshness."""
    out_dir.mkdir(parents=True, exist_ok=True)

    def read(name: str, kind: str, path: str) -> list[tuple[int, str, str, str]]:
        f = workloads / name
        if not f.exists():
            return []
        return [(int(a), kind, path, b) for a, b in (l.split("\t", 1) for l in f.read_text().splitlines())]

    batches = sorted(read("w2-events.tsv", "stock", "/stock-events") + read("w2-area-events.tsv", "area", "/area-events"),
                     key=lambda x: (x[0], x[1] != "stock"))
    probes = [json.loads(l) for l in (workloads / "w2-probes.jsonl").read_text().splitlines()]
    position = {(kind, at): i for i, (at, kind, _, _) in enumerate(batches)}
    w1 = subprocess.Popen(loadgen_cmd(running.url, workloads / "w1-0100.tsv", out_dir / "w1.json"))
    t0 = time.time() + 0.5
    sent_at: dict[tuple[str, int], float] = {}
    progress = threading.Condition()
    done_upto = [-1]  # index of the last batch whose POST has returned
    bad_posts: list[str] = []
    late: list[float] = []

    def sender() -> None:
        c = Client(running.url)
        for i, (at, kind, path, body) in enumerate(batches):
            due = t0 + at / 1e6 / speed
            if due > time.time():
                time.sleep(due - time.time())
            sent_at[(kind, at)] = time.time()
            late.append(sent_at[(kind, at)] - due)
            status, resp = c.request("POST", path, json.loads(body))
            if status != 202:
                bad_posts.append(f"{kind} batch at {at} µs: {status} {resp}")
            with progress:
                done_upto[0] = i
                progress.notify_all()
        c.close()

    def wait_for(i: int) -> None:
        with progress:
            progress.wait_for(lambda: done_upto[0] >= i)

    def probe(p: dict) -> dict:
        # Ask only once every batch before this event's has been sent: the state is then
        # `before`, however late the sender runs (nothing else touches this SKU nearby).
        key = (p.get("kind", "stock"), p["sent_us"])
        wait_for(position[key] - 1)
        c, answers, seen = Client(running.url), [], None
        pick = sku_item(p["sku"])
        while True:
            _, body = c.listing(p["query"])
            now = time.time()
            answers.append((now, body))
            sent = sent_at.get(key)
            if sent is not None:
                if pick(body) == p["after"] and seen is None:
                    seen = len(answers)
                if seen is not None and len(answers) - seen >= CONFIRM:
                    break
                if now - sent > PROBE_TIMEOUT:
                    break
            time.sleep(PROBE_EVERY)
        c.close()
        v = judge_probe(answers, p["before"], p["after"], sent_at[key], item_of=pick)
        return {"kind": key[0], "event": p["event"], "lag_s": v.lag_s, "wrong": v.wrong, "answers": len(answers)}

    t = threading.Thread(target=sender)
    t.start()
    with ThreadPoolExecutor(max_workers=64) as ex:
        results = list(ex.map(probe, probes))
    t.join()
    w1.send_signal(signal.SIGINT)
    w1.wait()

    def lags(kind: str) -> dict:
        xs = [r["lag_s"] if r["lag_s"] is not None else math.inf for r in results if r["kind"] == kind]
        return {"p50": pct(xs, 50), "p99": pct(xs, 99), "max": max(xs, default=None)}

    stock = [r for r in results if r["kind"] == "stock"]
    doc = {
        "probes": len(stock),
        "unseen": sum(1 for r in stock if r["lag_s"] is None),
        "wrong": [r for r in results if r["wrong"]],
        "lag_s": lags("stock"),
        "event_batches": len(batches),
        "bad_posts": bad_posts[:20],
        "sender_late_s": {"p99": pct(late, 99), "max": max(late, default=None)},
        "w1": json.loads((out_dir / "w1.json").read_text()),
        "speed": speed,
    }
    area = [r for r in results if r["kind"] == "area"]
    if area:
        doc["area"] = {"probes": len(area), "unseen": sum(1 for r in area if r["lag_s"] is None), "lag_s": lags("area")}
    (out_dir / "probes.json").write_text(json.dumps(results, indent=1) + "\n")
    return doc


# -- W3 ----------------------------------------------------------------------------


def _window_p99(logs: list[Path], start: float, end: float) -> dict:
    lat = []
    for log in logs:
        with log.open() as f:
            for r in csv.DictReader(f):
                if start <= int(r["scheduled_unix_us"]) / 1e6 <= end:
                    lat.append(int(r["latency_us"]))
    return {"requests": len(lat), "p99_ms": None if not lat else round(pct(lat, 99) / 1000, 2)}


def run_w3(running: Running, workloads: Path, out_dir: Path, *, speed: float = 1.0) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((workloads / "manifest.json").read_text())
    service, submit_us = manifest["w3"]["service"], manifest["w3"]["submit_us"]
    probes = [json.loads(l) for l in (workloads / "w3-probes.jsonl").read_text().splitlines()]

    # W1 at 100 req/s, again and again until the change has propagated.
    stop, logs, w1_runs = threading.Event(), [], []

    def load() -> None:
        i = 0
        while not stop.is_set():
            i += 1
            log, out = out_dir / f"w1-{i}.csv", out_dir / f"w1-{i}.json"
            proc = subprocess.Popen(loadgen_cmd(running.url, workloads / "w1-0100.tsv", out, log=log))
            while proc.poll() is None:
                if stop.wait(0.2):
                    proc.send_signal(signal.SIGINT)
                    proc.wait()
            logs.append(log)
            w1_runs.append(json.loads(out.read_text()))

    t0 = time.time()
    loader = threading.Thread(target=load)
    loader.start()
    c = Client(running.url)
    wrong_before = [i for i, p in enumerate(probes) if c.listing(p["query"])[1].get("page") != p["before"]]
    time.sleep(max(0.0, t0 + submit_us / 1e6 / speed - time.time()))
    path = (workloads / f"w3-{service}.parquet").resolve()
    submitted = time.time()
    status, resp = c.request("POST", "/rate-tables", {"service": service, "path": str(path)})
    c.close()

    # Every round asks all the probes that haven't confirmed yet, in parallel, then waits.
    # (One probe per worker until it confirmed made later probes start seconds after the
    # submit, which showed up as lag: about 5 s at S for a swap that took 30 ms.)
    local = threading.local()

    def ask(i: int) -> tuple[int, float, dict]:
        if not hasattr(local, "client"):
            local.client = Client(running.url)
        _, body = local.client.listing(probes[i]["query"])
        return i, time.time(), body

    answers: list[list] = [[] for _ in probes]
    seen: list[int | None] = [None] * len(probes)
    pending = set(range(len(probes)))
    with ThreadPoolExecutor(max_workers=16) as ex:
        while pending and time.time() - submitted <= W3_TIMEOUT:
            for i, t, body in ex.map(ask, sorted(pending)):
                answers[i].append((t, body))
                if seen[i] is None and body.get("page") == probes[i]["after"]:
                    seen[i] = len(answers[i])
                if seen[i] is not None and len(answers[i]) - seen[i] >= CONFIRM:
                    pending.discard(i)
            time.sleep(PROBE_EVERY * 5)
    results = []
    for i, p in enumerate(probes):
        v = judge_probe(answers[i], p["before"], p["after"], submitted)
        results.append({"lag_s": v.lag_s, "wrong": v.wrong})
    done = time.time()
    stop.set()
    loader.join()
    lags = [r["lag_s"] for r in results]
    propagation = None if any(l is None for l in lags) else max(lags)
    doc = {
        "service": service,
        "submit_status": status,
        "submit_response": resp,
        "probes": len(probes),
        "wrong_before_submit": wrong_before,
        "unseen": sum(1 for l in lags if l is None),
        "wrong": [r for r in results if r["wrong"]],
        "propagation_s": None if propagation is None else round(propagation, 2),
        "w1_during": _window_p99(logs, submitted, submitted + (propagation if propagation is not None else done - submitted)),
        "w1_before": _window_p99(logs, t0 + min(60.0, (submitted - t0) / 2), submitted),  # past the warm-up
        "w1_runs": len(w1_runs),
        "speed": speed,
    }
    return doc
