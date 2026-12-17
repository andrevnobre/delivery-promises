"""Command line.

    uv run python -m promise_gen generate S          # → data/generated/S-42
    uv run python -m promise_gen generate L --seed 7
    uv run python -m promise_gen validate S          # load + oracle on a sample
    uv run python -m promise_gen queries M --seed 7  # add the search queries (#37) to an existing dataset
    uv run python -m promise_gen geo M --seed 7      # add the drawn delivery areas (#45) to an existing dataset
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "data" / "raw"


def out_dir(scale: str, seed: int) -> Path:
    return ROOT / "data" / "generated" / f"{scale}-{seed}"


def main() -> None:
    p = argparse.ArgumentParser(prog="promise_gen")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("generate", "validate", "queries", "geo"):
        s = sub.add_parser(name)
        s.add_argument("scale", choices=["S", "M", "L"])
        s.add_argument("--seed", type=int, default=42)
    sub.choices["validate"].add_argument("--samples", type=int, default=2000)
    args = p.parse_args()

    if args.cmd == "generate":
        from .write import write_dataset

        m = write_dataset(RAW, out_dir(args.scale, args.seed), args.scale, args.seed)
        print(json.dumps({"counts": m["counts"], "generation_seconds": m["generation_seconds"]}, indent=2))
    elif args.cmd == "geo":
        from .write import add_geo

        print(json.dumps({k: v for k, v in add_geo(RAW, out_dir(args.scale, args.seed))["counts"].items() if k.startswith("geo_")}, indent=2))
    elif args.cmd == "queries":
        from .write import add_queries

        print(json.dumps(add_queries(out_dir(args.scale, args.seed))["counts"], indent=2))
    else:
        from .validate import validate

        print(json.dumps(validate(out_dir(args.scale, args.seed), RAW, args.samples, args.seed), indent=2))


if __name__ == "__main__":
    main()
