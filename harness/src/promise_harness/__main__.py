"""Command line.

    uv run python -m promise_harness workload S            # data/generated/S-42 → data/workloads/S-42
    uv run python -m promise_harness workload L --seed 7
    uv run python -m promise_harness expected M            # oracle answers for correctness.jsonl
    uv run python -m promise_harness golden-dataset        # golden/ as Parquet → data/generated/golden
    uv run python -m promise_harness check --target http://127.0.0.1:8080 --golden
    uv run python -m promise_harness check --target http://127.0.0.1:8080 --workloads M-42
    uv run python -m promise_harness run noop M            # calibration: W1 only
    uv run python -m promise_harness run c-rust L              # seed 7: tuning
    uv run python -m promise_harness run c-rust L --seed 42 --final   # the one measurement (Phase 5)
    uv run python -m promise_harness report                # results/SUMMARY.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "data" / "raw"


def main() -> None:
    p = argparse.ArgumentParser(prog="promise_harness")
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("workload")
    w.add_argument("scale", choices=["S", "M", "L"])
    w.add_argument("--seed", type=int, default=42)
    e = sub.add_parser("expected")
    e.add_argument("scale", choices=["S", "M", "L"])
    e.add_argument("--seed", type=int, default=42)
    e.add_argument("--variant", help="a derived dataset, e.g. stat-H: data/generated/<scale>-<seed>-<variant>, same queries")
    sub.add_parser("golden-dataset")
    c = sub.add_parser("check")
    c.add_argument("--target", required=True)
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--golden", action="store_true")
    g.add_argument("--workloads", help="e.g. M-42")
    c.add_argument("--limit", type=int)
    c.add_argument("--out", type=Path)
    r = sub.add_parser("run")
    r.add_argument("candidate")
    r.add_argument("scale", choices=["S", "M", "L"])
    r.add_argument("--seed", type=int, default=7, help="7: tuning (default); 42: measurement, with --final")
    r.add_argument("--final", action="store_true", help="the one measurement run on seed 42, with the configuration frozen (protocol section 3)")
    r.add_argument("--reps", type=int, default=3)
    r.add_argument("--quick", action="store_true", help="short development run; never counts")
    r.add_argument("--yes", action="store_true", help="don't wait for the checklist confirmation")
    r.add_argument("--out", type=Path, help="results root (default: results/)")
    sub.add_parser("report")
    args = p.parse_args()

    if args.cmd == "workload":
        from .workload import write_workloads

        name = f"{args.scale}-{args.seed}"
        doc = write_workloads(ROOT / "data" / "generated" / name, RAW, ROOT / "data" / "workloads" / name)
        print(json.dumps({"counts": doc["counts"], "seconds": doc["seconds"]}, indent=2))
    elif args.cmd == "expected":
        import time

        from .expected import write_expected

        name, t0 = f"{args.scale}-{args.seed}", time.perf_counter()
        if args.variant:
            # Same workloads as the base dataset, answers from the variant's tables.
            base, name = ROOT / "data" / "workloads" / name, f"{name}-{args.variant}"
            wd = ROOT / "data" / "workloads" / name
            wd.mkdir(parents=True, exist_ok=True)
            for f in base.iterdir():
                if f.name != "expected.jsonl" and not (wd / f.name).exists():
                    (wd / f.name).symlink_to(Path("..") / base.name / f.name)
        n = write_expected(ROOT / "data" / "generated" / name, ROOT / "data" / "workloads" / name)
        print(json.dumps({"expected": n, "seconds": round(time.perf_counter() - t0, 1)}))
    elif args.cmd == "golden-dataset":
        from .golden import write_golden_dataset

        write_golden_dataset(ROOT / "data" / "generated" / "golden")
    elif args.cmd == "check":
        from .check import check_golden, check_sample
        from .golden import golden_checks

        if args.golden:
            report = check_golden(args.target, golden_checks())
        else:
            report = check_sample(args.target, ROOT / "data" / "workloads" / args.workloads, args.limit)
        doc = report.as_json()
        if args.out:
            args.out.write_text(json.dumps(doc, indent=2) + "\n")
        print(json.dumps({k: v for k, v in doc.items() if k != "failures"}))
        for f in doc["failures"][:10]:
            print(f"\n{f['name']}  {json.dumps(f['query'])}")
            for line in f["diff"]:
                print(f"  {line}")
        raise SystemExit(0 if report.passed else 1)
    elif args.cmd == "run":
        from .runner import run_protocol

        if args.seed == 42 and (args.quick or not args.final):
            raise SystemExit("seed 42 is measured once, after tuning (protocol section 3): use --final, and never with --quick")
        if args.final and args.seed != 42:
            raise SystemExit("--final is the seed 42 measurement")
        s = run_protocol(args.candidate, args.scale, args.seed, reps=args.reps, quick=args.quick, yes=args.yes, out_root=args.out)
        print((Path(s["results"]) / "summary.md").read_text())
    elif args.cmd == "report":
        from .runner import report

        (ROOT / "results").mkdir(exist_ok=True)
        (ROOT / "results" / "SUMMARY.md").write_text(report(ROOT / "results"))
        print((ROOT / "results" / "SUMMARY.md").read_text())


if __name__ == "__main__":
    main()
