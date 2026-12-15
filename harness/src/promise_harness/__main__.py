"""Command line.

    uv run python -m promise_harness workload S            # data/generated/S-42 → data/workloads/S-42
    uv run python -m promise_harness workload L --seed 7
    uv run python -m promise_harness expected M            # oracle answers for correctness.jsonl
    uv run python -m promise_harness golden-dataset        # golden/ as Parquet → data/generated/golden
    uv run python -m promise_harness check --target http://127.0.0.1:8080 --golden
    uv run python -m promise_harness check --target http://127.0.0.1:8080 --workloads M-42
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
    sub.add_parser("golden-dataset")
    c = sub.add_parser("check")
    c.add_argument("--target", required=True)
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--golden", action="store_true")
    g.add_argument("--workloads", help="e.g. M-42")
    c.add_argument("--limit", type=int)
    c.add_argument("--out", type=Path)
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


if __name__ == "__main__":
    main()
