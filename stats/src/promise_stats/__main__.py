"""uv run python -m promise_stats evaluate M [--seed 7] [--estimators T,G] [--final]"""

from __future__ import annotations

import argparse
import sys
import time

from .estimators import registry
from .evaluate import evaluate, final_split, format_reports, tuning_split
from .history import MEASUREMENT_SEED, load


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="promise_stats")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("evaluate", help="score estimators on the history")
    e.add_argument("scale", choices=["S", "M", "L"])
    e.add_argument("--seed", type=int, default=7)
    e.add_argument("--estimators", default=None, help="comma-separated, default all")
    e.add_argument("--final", action="store_true", help="seed 42, May holdout: once, after tuning is frozen")
    a = p.parse_args(argv)

    seed = MEASUREMENT_SEED if a.final else a.seed
    t0 = time.time()
    h = load(a.scale, seed, final=a.final)
    split = final_split(h) if a.final else tuning_split(h)
    est = registry()
    names = a.estimators.split(",") if a.estimators else list(est)
    reports = {}
    for n in names:
        m = est[n]
        m.fit(h, split.fit)
        reports[n] = evaluate(h, split, m.offset(h, split.eval))
    print(f"{a.scale}-{seed}, {split.name}: {len(split.fit):,} fitting, {len(split.eval):,} evaluated ({time.time() - t0:.1f} s)\n")
    print(format_reports(reports))
    return 0


if __name__ == "__main__":
    sys.exit(main())
