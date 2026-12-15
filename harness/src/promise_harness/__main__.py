"""Command line.

    uv run python -m promise_harness workload S            # data/generated/S-42 → data/workloads/S-42
    uv run python -m promise_harness workload L --seed 7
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
    args = p.parse_args()

    if args.cmd == "workload":
        from .workload import write_workloads

        name = f"{args.scale}-{args.seed}"
        doc = write_workloads(ROOT / "data" / "generated" / name, RAW, ROOT / "data" / "workloads" / name)
        print(json.dumps({"counts": doc["counts"], "seconds": doc["seconds"]}, indent=2))


if __name__ == "__main__":
    main()
