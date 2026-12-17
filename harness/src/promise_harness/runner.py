"""#20: one command runs a candidate through the protocol for a scale.

    uv run python -m promise_harness run <candidate> M --seed 42

Order (protocol sections 4 to 9), each phase on a freshly started candidate:

1. build the load generator and the candidate;
2. golden cases, candidate started on data/generated/golden;
3. W1: start (a W4 sample), correctness sample, then the rate ladder: each rate `reps`
   times, median p99, stop after the first rate whose median p99 is over twice the gate;
4. W2, `reps` times: start (W4 sample), events + probes while W1 runs at 100 req/s;
5. W3, `reps` times: start (W4 sample), new tables during W1 at 100 req/s.

A correctness failure stops the run: numbers of an incorrect candidate don't count.
The no-op candidate only gets W1 (it answers nothing correctly by design): that's the
harness calibration.

Results go to results/<candidate>/<scale>-<seed>/<UTC time>/: env.json (machine,
checklist, versions), golden.json, correctness.json, w1/, w2-N/, w3-N/, w4.json,
summary.json and summary.md. `--quick` shortens everything for development; such runs
are marked and never count.

With `search` (Phase 6, docs/search-protocol.md) the workloads are <scale>-<seed>-search,
results go to results/<candidate>/<scale>-<seed>-search/, golden cases run as search
listings, and the shop's search stand-in is started for the golden dataset and then for
the dataset; its URL goes to the candidate as {search}. Before every fresh start the
indexes a candidate added to the stand-in are dropped. The stand-in's memory is recorded
alone and after W1, with the candidate's indexes, as section 7 asks.
"""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from .check import check_golden, check_sample
from .golden import golden_checks, golden_geo_checks
from .measure import build_loadgen, cold_start, run_w1, run_w2, run_w3
from .procs import ROOT, Candidate, MemorySampler

GATES = {  # protocol section 7; S (development only) uses M's
    "M": {"p99_ms": 50, "freshness_p99_s": 5, "propagation_s": 120, "memory_gb": 8},
    "L": {"p99_ms": 100, "freshness_p99_s": 10, "propagation_s": 600, "memory_gb": 16},
}
GATE_RATE = 100
READY_TIMEOUT = {"S": 300, "M": 1800, "L": 3 * 3600, "golden": 300}


def _cmd(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"


def _machine() -> dict:
    if sys.platform == "darwin":
        return {
            "cpu": _cmd(["sysctl", "-n", "machdep.cpu.brand_string"]),
            "cores": _cmd(["sysctl", "-n", "hw.ncpu"]),
            "memory_gb": round(int(_cmd(["sysctl", "-n", "hw.memsize"]) or 0) / 2**30, 1),
            "os": f"{_cmd(['sw_vers', '-productName'])} {_cmd(['sw_vers', '-productVersion'])}",
        }
    # Linux (amendment 4: the final measurement on an EC2 instance).
    mem = re.search(r"MemTotal:\s+(\d+) kB", Path("/proc/meminfo").read_text())
    osr = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', Path("/etc/os-release").read_text(), re.M))
    imds = "http://169.254.169.254/latest/meta-data/"
    token = _cmd(["curl", "-s", "-m", "2", "-X", "PUT", "http://169.254.169.254/latest/api/token",
                  "-H", "X-aws-ec2-metadata-token-ttl-seconds: 60"])
    meta = lambda k: _cmd(["curl", "-s", "-m", "2", "-H", f"X-aws-ec2-metadata-token: {token}", imds + k])  # noqa: E731
    return {
        "cpu": _cmd(["sh", "-c", "lscpu | sed -n 's/^Model name: *//p' | head -1"]),
        "cores": _cmd(["nproc"]),
        "memory_gb": round(int(mem.group(1)) / 2**20, 1) if mem else None,
        "os": f"{osr.get('PRETTY_NAME', 'Linux')}, kernel {platform.release()}",
        "instance_type": meta("instance-type"),
        "availability_zone": meta("placement/availability-zone"),
    }


def environment() -> dict:
    return {
        "time_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": _machine(),
        "versions": {
            "python": platform.python_version(),
            "uv": _cmd(["uv", "--version"]),
            "go": _cmd(["go", "version"]),
            "rustc": _cmd(["rustc", "--version"]),
            "docker": _cmd(["docker", "--version"]),
        },
        "repo": {
            "commit": _cmd(["git", "-C", str(ROOT), "rev-parse", "HEAD"]),
            "dirty": bool(_cmd(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"])),
        },
    }


def checklist(yes: bool) -> dict:
    """Protocol section 9. Power and Wi-Fi are read from the system; closed apps can't be.
    On Linux (amendment 4, a dedicated server) the load average before the run stands in."""
    if sys.platform != "darwin":
        items = {"dedicated server": True, "load average before the run": _cmd(["cat", "/proc/loadavg"])}
        print(f"\nMachine (amendment 4): load average {items['load average before the run']}", file=sys.stderr)
        return items
    power = _cmd(["pmset", "-g", "batt"])
    wifi = _cmd(["networksetup", "-getairportpower", "en0"])
    items = {
        "mains power": "AC Power" in power,
        "Wi-Fi off": wifi.endswith("Off"),
        "other apps closed": None,
    }
    print("\nMachine checklist (protocol section 9):", file=sys.stderr)
    for k, v in items.items():
        mark = "?" if v is None else ("ok" if v else "NO")
        print(f"  [{mark:>2}] {k}", file=sys.stderr)
    if not yes:
        input("Close other apps, then press Enter to start (Ctrl-C to cancel) ")
    items["other apps closed"] = "confirmed" if not yes else "assumed (--yes)"
    return items


def median_min_max(values: list[float | None]) -> dict:
    v = sorted(x for x in values if x is not None)
    if not v:
        return {"median": None, "min": None, "max": None, "missing": len(values)}
    return {"median": v[len(v) // 2], "min": v[0], "max": v[-1], "missing": len(values) - len(v)}


def run_protocol(name: str, scale: str, seed: int, *, reps: int = 3, quick: bool = False, yes: bool = False,
                 out_root: Path | None = None, search: bool = False, geo: bool = False) -> dict:
    """`geo`: Phase 7 (docs/geo-protocol.md): workloads <scale>-<seed>-geo, golden/geo as well
    as golden/, and the area change lag gate."""
    if search and geo:
        raise SystemExit("--search and --geo don't go together")
    cand = Candidate.load(name)
    data = ROOT / "data" / "generated" / f"{scale}-{seed}"
    tag = f"{scale}-{seed}" + ("-search" if search else "-geo" if geo else "")
    wl = ROOT / "data" / "workloads" / tag
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + ("-quick" if quick else "")
    out = (out_root or ROOT / "results") / name / tag / stamp
    out.mkdir(parents=True)
    noop = name == "noop"
    needed = [data / "manifest.json", wl / "manifest.json"] + (
        [] if noop else [wl / "expected.jsonl", ROOT / "data" / "generated" / "golden" / "manifest.json"]
    ) + ([ROOT / "data" / "search" / f"{scale}-{seed}" / "standin.json"] if search else []) + (
        [ROOT / "data" / "generated" / "golden-geo" / "manifest.json", data / "geo_areas.parquet"] if geo and not noop else []
    )
    missing = [str(p.relative_to(ROOT)) for p in needed if not p.exists()]
    if missing:
        out.rmdir()
        raise SystemExit(
            "missing: " + ", ".join(missing) + f"\n(promise_gen generate {scale} --seed {seed}; promise_harness workload / "
            f"expected {scale} --seed {seed}{' --search' if search else ' --geo' if geo else ''}; promise_harness golden-dataset"
            f"{f'; promise_gen geo {scale} --seed {seed}' if geo else ''}"
            f"{f'; promise_harness search build {scale}-{seed}' if search else ''})"
        )
    gates = GATES.get(scale, GATES["M"])
    manifest = json.loads((wl / "manifest.json").read_text())
    rates = [25, 100] if quick else manifest["rates"]
    w1_kw = {"limit": 20.0, "warmup": 5.0} if quick else {}
    speed = 6.0 if quick else 1.0
    reps = 1 if quick else reps

    env = environment() | {"candidate": name, "scale": scale, "seed": seed, "quick": quick, "reps": reps, "search": search, "geo": geo}
    env["checklist"] = checklist(yes or quick)
    env["candidate_versions"] = cand.versions()
    (out / "env.json").write_text(json.dumps(env, indent=2) + "\n")
    summary: dict = {"candidate": name, "scale": scale, "seed": seed, "quick": quick, "results": str(out)}
    if search:
        from . import search_standin as standin

        summary["search"] = True

    def log(msg: str) -> None:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)

    def save() -> dict:
        shutil.rmtree(out / "work", ignore_errors=True)  # indexes can be large; their size is in w4.json
        (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        (out / "summary.md").write_text(summary_markdown(summary))
        return summary

    build_loadgen()
    summary["build_s"] = round(cand.build(out / "build.log"), 1)
    log(f"built {name} in {summary['build_s']} s")
    cold: list[dict] = []

    def fresh(tag: str, dataset: Path = data, workloads: Path | None = wl):
        if search:
            dropped = standin.reset()
            if dropped:
                log(f"search stand-in: dropped the candidate's indexes {dropped}")
        r = cand.start(dataset, out / "work", out / f"{tag}.log", search=standin.URL if search else None)
        s = MemorySampler(r).__enter__()
        try:
            w4 = cold_start(r, s, None if noop else workloads, READY_TIMEOUT.get(scale, 3600))
        except Exception:
            s.__exit__(None, None, None)
            r.stop()
            raise
        if dataset == data:
            cold.append(w4 | {"phase": tag})
        log(f"{tag}: ready in {w4['ready_s']} s, peak {w4['peak_memory_gb']} GB")
        return r, s

    def stop(r, s) -> None:
        s.__exit__(None, None, None)
        r.stop()

    # 2. Golden cases.
    if not noop:
        if search:
            doc = standin.build(ROOT, "golden")  # tiny: rebuilt every run, so it matches the golden dataset
            if doc["problems"]:
                raise SystemExit(f"golden search stand-in: {doc['problems']}")
            standin.up(ROOT, "golden")
        r, s = fresh("golden", ROOT / "data" / "generated" / "golden", None)
        rep = check_golden(r.url, golden_checks(search=search))
        stop(r, s)
        if geo:  # Phase 7: the drawn-area cases too, on their own dataset
            r, s = fresh("golden-geo", ROOT / "data" / "generated" / "golden-geo", None)
            rep_geo = check_golden(r.url, golden_geo_checks())
            stop(r, s)
            rep.checked += rep_geo.checked
            rep.failed += rep_geo.failed
        (out / "golden.json").write_text(json.dumps(rep.as_json(), indent=2) + "\n")
        summary["golden"] = {"checked": rep.checked, "failed": len(rep.failed)}
        log(f"golden: {rep.checked - len(rep.failed)}/{rep.checked}")
        if not rep.passed:
            summary["verdict"] = "incorrect (golden cases)"
            return save()

    # 3. Correctness sample and W1 ladder.
    if search:
        standin.up(ROOT, f"{scale}-{seed}")
        warm_s = standin.warm(data)
        time.sleep(5)
        summary["search_standin"] = {"alone": standin.footprint(), "warm_s": warm_s}
    r, s = fresh("w1")
    try:
        if not noop:
            rep = check_sample(r.url, wl, 200 if quick else None)
            (out / "correctness.json").write_text(json.dumps(rep.as_json(), indent=2) + "\n")
            summary["correctness"] = {"checked": rep.checked, "failed": len(rep.failed)}
            log(f"correctness: {rep.checked - len(rep.failed)}/{rep.checked}")
            if not rep.passed:
                summary["verdict"] = "incorrect (sampled queries)"
                return save()
        (out / "w1").mkdir()
        steps = []
        for rate in rates:
            runs = []
            for i in range(1, reps + 1):
                res = run_w1(r, s, wl / f"w1-{rate:04d}.tsv", out / "w1" / f"{rate:04d}-{i}.json", **w1_kw)
                runs.append(res)
                log(f"W1 {rate} req/s #{i}: p99 {res['latency_us']['p99'] / 1000:.1f} ms, errors {res['errors']}, "
                    f"memory {res['memory'].get('max_gb')} GB")
                time.sleep(1 if quick else 5)
            p99 = sorted(x["latency_us"]["p99"] for x in runs)[len(runs) // 2] / 1000
            errors = sum(x["errors"] for x in runs)
            steps.append({
                "rate": rate, "p99_ms": p99, "p50_ms": sorted(x["latency_us"]["p50"] for x in runs)[len(runs) // 2] / 1000,
                "p999_ms": sorted(x["latency_us"]["p999"] for x in runs)[len(runs) // 2] / 1000,
                "errors": errors, "pass": p99 <= gates["p99_ms"] and errors == 0,
                "memory_max_gb": max(x["memory"].get("max_gb") or 0 for x in runs),
                "p99_runs_ms": [x["latency_us"]["p99"] / 1000 for x in runs],
                **({"search": sorted(runs, key=lambda x: x["latency_us"]["p99"])[len(runs) // 2].get("search")} if search else {}),
                **({"shape_tests": sorted(runs, key=lambda x: x["latency_us"]["p99"])[len(runs) // 2].get("shape_tests")} if geo else {}),
            })
            if p99 > 2 * gates["p99_ms"]:
                break
        summary["w1"] = steps
        summary["throughput"] = max((x["rate"] for x in steps if x["pass"]), default=0)
        at_gate = next((x for x in steps if x["rate"] == GATE_RATE), None)
        summary["p99_at_100_ms"] = at_gate["p99_ms"] if at_gate else None
        summary["memory_gb"] = at_gate["memory_max_gb"] if at_gate else None
        if search:
            fp = standin.footprint()
            summary["search_standin"]["after_w1"] = fp
            added = max(0, fp["memory_bytes"] - summary["search_standin"]["alone"]["memory_bytes"]) / 1e9
            summary["search_memory_added_gb"] = round(added, 2)
            if summary["memory_gb"] is not None:  # section 8: what the candidate's indexes add counts
                summary["memory_gb"] = round(summary["memory_gb"] + added, 2)
            if fp["items_docs"] != summary["search_standin"]["alone"]["items_docs"] or fp["items_deleted"]:
                summary["verdict"] = "invalid (the candidate changed the search index)"
                return save()
    finally:
        stop(r, s)

    # 4. W2 and 5. W3.
    if not noop:
        w2 = []
        for i in range(1, reps + 1):
            r, s = fresh(f"w2-{i}")
            try:
                doc = run_w2(r, wl, out / f"w2-{i}", speed=speed)
            finally:
                stop(r, s)
            (out / f"w2-{i}" / "w2.json").write_text(json.dumps(doc, indent=2) + "\n")
            w2.append(doc)
            log(f"W2 #{i}: lag p50 {doc['lag_s']['p50']} s, p99 {doc['lag_s']['p99']} s, unseen {doc['unseen']}, "
                f"wrong {len(doc['wrong'])}")
        summary["w2"] = {
            "freshness_p99_s": median_min_max([d["lag_s"]["p99"] for d in w2]),
            "freshness_p50_s": median_min_max([d["lag_s"]["p50"] for d in w2]),
            "freshness_max_s": median_min_max([d["lag_s"]["max"] for d in w2]),
            "unseen": sum(d["unseen"] for d in w2),
            "wrong": sum(len(d["wrong"]) for d in w2),
            "bad_posts": sum(len(d["bad_posts"]) for d in w2),
        }
        if geo:
            summary["w2"]["area_lag_p99_s"] = median_min_max([d.get("area", {}).get("lag_s", {}).get("p99") for d in w2])
            summary["w2"]["area_lag_p50_s"] = median_min_max([d.get("area", {}).get("lag_s", {}).get("p50") for d in w2])
            summary["w2"]["area_unseen"] = sum(d.get("area", {}).get("unseen", 0) for d in w2)
        w3 = []
        for i in range(1, reps + 1):
            r, s = fresh(f"w3-{i}")
            try:
                doc = run_w3(r, wl, out / f"w3-{i}", speed=speed)
            finally:
                stop(r, s)
            (out / f"w3-{i}" / "w3.json").write_text(json.dumps(doc, indent=2) + "\n")
            w3.append(doc)
            log(f"W3 #{i}: propagation {doc['propagation_s']} s, W1 p99 during {doc['w1_during']['p99_ms']} ms, "
                f"wrong {len(doc['wrong'])}")
        summary["w3"] = {
            "propagation_s": median_min_max([d["propagation_s"] for d in w3]),
            "w1_p99_during_ms": median_min_max([d["w1_during"]["p99_ms"] for d in w3]),
            "w1_p99_before_ms": median_min_max([d["w1_before"]["p99_ms"] for d in w3]),
            "wrong": sum(len(d["wrong"]) + len(d["wrong_before_submit"]) for d in w3),
            "unseen": sum(d["unseen"] for d in w3),
            "submit_errors": sum(d["submit_status"] != 202 for d in w3),
        }

    (out / "w4.json").write_text(json.dumps(cold, indent=2) + "\n")
    summary["w4"] = {
        "first_correct_s": median_min_max([c["first_correct_s"] or c["ready_s"] for c in cold]),
        "peak_memory_gb": median_min_max([c["peak_memory_gb"] for c in cold]),
        "index_size_gb": median_min_max([c["index_size_gb"] for c in cold]),
        "starts": len(cold),
    }
    if search:
        standin.down()
    summary["gates"] = gate_verdicts(summary, gates)
    summary["verdict"] = (
        "calibration" if noop else ("pass" if all(g["pass"] for g in summary["gates"].values()) else "fail")
    )
    return save()


def gate_verdicts(s: dict, gates: dict) -> dict:
    out = {}
    p99 = s.get("p99_at_100_ms")
    out["p99 at 100 req/s"] = {"value_ms": p99, "gate_ms": gates["p99_ms"], "pass": p99 is not None and p99 <= gates["p99_ms"]}
    mem = s.get("memory_gb")
    out["steady-state memory"] = {"value_gb": mem, "gate_gb": gates["memory_gb"], "pass": mem is not None and mem <= gates["memory_gb"]}
    if "w2" in s:
        f = s["w2"]["freshness_p99_s"]["median"]
        out["freshness p99"] = {"value_s": f, "gate_s": gates["freshness_p99_s"],
                                "pass": f is not None and f <= gates["freshness_p99_s"] and s["w2"]["wrong"] == 0 and s["w2"]["bad_posts"] == 0}
    if "area_lag_p99_s" in s.get("w2", {}):  # Phase 7, geo protocol section 8: the stock gate's values
        a = s["w2"]["area_lag_p99_s"]["median"]
        out["area change lag p99"] = {"value_s": a, "gate_s": gates["freshness_p99_s"],
                                      "pass": a is not None and a <= gates["freshness_p99_s"] and s["w2"]["wrong"] == 0}
    if "w3" in s:
        p = s["w3"]["propagation_s"]["median"]
        out["rate change propagation"] = {"value_s": p, "gate_s": gates["propagation_s"],
                                          "pass": p is not None and p <= gates["propagation_s"] and s["w3"]["wrong"] == 0}
    if "correctness" in s:
        out["correctness"] = {"pass": s["correctness"]["failed"] == 0 and s.get("golden", {}).get("failed", 0) == 0}
    return out


def _fmt(v, unit: str = "") -> str:
    if v is None:
        return "–"
    if isinstance(v, float):
        v = "∞" if v == float("inf") else f"{v:,.2f}".rstrip("0").rstrip(".")
    return f"{v}{unit}"


def summary_markdown(s: dict) -> str:
    lines = [f"# {s['candidate']} · {s['scale']}-{s['seed']}" + (" · QUICK (doesn't count)" if s.get("quick") else ""), ""]
    lines.append(f"Verdict: **{s.get('verdict', 'incomplete')}**")
    if s.get("throughput") is not None:
        lines.append(f"\nThroughput: **{s['throughput']} req/s** (highest rate with median p99 within the gate and no errors)")
    if s.get("gates"):
        lines += ["", "| Gate | Value | Limit | |", "|---|---:|---:|---|"]
        for k, g in s["gates"].items():
            val = next((v for kk, v in g.items() if kk.startswith("value")), None)
            unit = next((kk.split("_")[1] for kk in g if kk.startswith("value")), "").replace("gb", "GB")
            lim = next((v for kk, v in g.items() if kk.startswith("gate")), None)
            lines.append(f"| {k} | {_fmt(val, ' ' + unit if unit else '')} | {_fmt(lim, ' ' + unit if unit else '')} | {'pass' if g['pass'] else '**fail**'} |")
    if s.get("w1"):
        lines += ["", "## W1 ladder (median of repetitions)", "", "| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |",
                  "|---:|---:|---:|---:|---:|---:|---|"]
        for x in s["w1"]:
            lines.append(f"| {x['rate']} | {_fmt(x['p50_ms'])} | {_fmt(x['p99_ms'])} | {_fmt(x['p999_ms'])} | {x['errors']} | "
                         f"{_fmt(x['memory_max_gb'])} | {'pass' if x['pass'] else 'over'} |")
    if s.get("w2"):
        w = s["w2"]
        lines += ["", "## W2 freshness", "", f"Lag p50 {_fmt(w['freshness_p50_s']['median'], ' s')}, "
                  f"p99 {_fmt(w['freshness_p99_s']['median'], ' s')} (min {_fmt(w['freshness_p99_s']['min'])}, max {_fmt(w['freshness_p99_s']['max'])}), "
                  f"max {_fmt(w['freshness_max_s']['median'], ' s')}. Unseen probes: {w['unseen']}. Wrong answers: {w['wrong']}."]
        if "area_lag_p99_s" in w:
            lines += ["", f"Area change lag p50 {_fmt(w['area_lag_p50_s']['median'], ' s')}, p99 {_fmt(w['area_lag_p99_s']['median'], ' s')} "
                      f"(min {_fmt(w['area_lag_p99_s']['min'])}, max {_fmt(w['area_lag_p99_s']['max'])}). Unseen area probes: {w['area_unseen']}."]
    if s.get("w3"):
        w = s["w3"]
        lines += ["", "## W3 rate change", "", f"Propagation {_fmt(w['propagation_s']['median'], ' s')} "
                  f"(min {_fmt(w['propagation_s']['min'])}, max {_fmt(w['propagation_s']['max'])}). "
                  f"W1 p99 meanwhile {_fmt(w['w1_p99_during_ms']['median'], ' ms')}, before {_fmt(w['w1_p99_before_ms']['median'], ' ms')}. "
                  f"Wrong answers: {w['wrong']}."]
    if s.get("w4"):
        w = s["w4"]
        lines += ["", "## W4 cold build", "", f"First correct answer after {_fmt(w['first_correct_s']['median'], ' s')} "
                  f"(min {_fmt(w['first_correct_s']['min'])}, max {_fmt(w['first_correct_s']['max'])}, {w['starts']} starts). "
                  f"Peak memory {_fmt(w['peak_memory_gb']['median'], ' GB')}. Index on disk {_fmt(w['index_size_gb']['median'], ' GB')}."]
    lines += ["", f"Files: `{s['results']}`", ""]
    return "\n".join(lines)


def report(results: Path) -> str:
    """One table over the latest full (non-quick) run of every candidate and dataset."""
    rows = []
    for summ in sorted(results.glob("*/*/*/summary.json")):
        s = json.loads(summ.read_text())
        if s.get("quick"):
            continue
        rows.append(((s["candidate"], s["scale"], s["seed"]), summ.parent.name, s))
    latest = {}
    for key, stamp, s in rows:
        if key not in latest or stamp > latest[key][0]:
            latest[key] = (stamp, s)
    out = ["# Results", "", "Latest full run per candidate and dataset. Generated by `promise_harness report`.", "",
           "| Candidate | Data | Verdict | Throughput req/s | p99 @100 ms | Memory GB | Freshness p99 s | Propagation s | First correct s | Run |",
           "|---|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for (cand, scale, seed), (stamp, s) in sorted(latest.items()):
        out.append(
            f"| {cand} | {scale}-{seed} | {s.get('verdict')} | {_fmt(s.get('throughput'))} | {_fmt(s.get('p99_at_100_ms'))} | "
            f"{_fmt(s.get('memory_gb'))} | {_fmt(s.get('w2', {}).get('freshness_p99_s', {}).get('median'))} | "
            f"{_fmt(s.get('w3', {}).get('propagation_s', {}).get('median'))} | {_fmt(s.get('w4', {}).get('first_correct_s', {}).get('median'))} | {stamp} |"
        )
    return "\n".join(out) + "\n"
