"""uv run python -m promise_stats evaluate M [--seed 7] [--estimators T,G] [--final]"""

from __future__ import annotations

import argparse
import json
import sys
import time

from .estimators import offsets_for, registry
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
    e.add_argument("--ceiling", action="store_true", help="add the ceiling (reads history_truth; report only)")
    t = sub.add_parser("tune", help="grid search on seed 7, April")
    t.add_argument("scale", choices=["S", "M", "L"])
    t.add_argument("--margin", type=float, default=0.0, help="extra on-time share required to count as passing")
    d = sub.add_parser("dataset", help="write the statistical dataset: rate tables with learned transit")
    d.add_argument("scale", choices=["S", "M", "L"])
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--estimator", default="H")
    d.add_argument("--final", action="store_true", help="seed 42: fit on January–April only")
    li = sub.add_parser("listing", help="listing effect: oracle answers with the table vs a statistical variant")
    li.add_argument("workloads", help="e.g. M-7")
    li.add_argument("--variant", default="stat-H")
    a = p.parse_args(argv)

    if a.cmd == "listing":
        from .history import ROOT
        from .listing import listing_effect

        w = ROOT / "data" / "workloads"
        print(json.dumps(listing_effect(w / a.workloads, w / f"{a.workloads}-{a.variant}"), indent=2))
        return 0

    if a.cmd == "dataset":
        import numpy as np

        from .dataset import check, write_statistical
        from .history import dataset_dir

        seed = MEASUREMENT_SEED if a.final else a.seed
        h = load(a.scale, seed, final=a.final)
        fit = np.flatnonzero(h.month <= 4)  # the whole train period; May never
        est = registry()[a.estimator]
        est.fit(h, fit)
        src = dataset_dir(a.scale, seed)
        dst = src.parent / f"{src.name}-stat-{a.estimator}"
        t0 = time.time()
        m = write_statistical(src, dst, h, est, "January–April")
        bad = check(dst, h, est, fit)
        print(f"{dst}: {m['counts']['rate_rows']:,} rate rows (source {json.loads((src / 'manifest.json').read_text())['counts']['rate_rows']:,}), "
              f"{time.time() - t0:.1f} s; {len(fit):,} shipments looked up, {bad} mismatches")
        return 1 if bad else 0

    if a.cmd == "tune":
        from .tune import run

        h = load(a.scale, 7)
        rows = run(h)
        print("| Configuration | On time | Promise (days) | Worst group | Passes |")
        print("|---|---:|---:|---|---|")
        for name, r in rows:
            ok = r.on_time >= 0.90 + a.margin and r.worst_group >= 0.80 + a.margin
            print(f"| {name} | {r.on_time:.2%} | {r.promise_days:.3f} | {r.worst_group:.1%} ({r.worst_group_name}) | {'yes' if ok else 'no'} |")
        return 0

    seed = MEASUREMENT_SEED if a.final else a.seed
    t0 = time.time()
    h = load(a.scale, seed, final=a.final)
    split = final_split(h) if a.final else tuning_split(h)
    est = registry()
    names = a.estimators.split(",") if a.estimators else list(est)
    if a.ceiling:
        from .ceiling import Ceiling
        from .history import dataset_dir

        est["ceiling"] = Ceiling(q=0.85, directory=dataset_dir(a.scale, seed))
        names.append("ceiling")
    reports = {}
    for n in names:
        m = est[n]
        m.fit(h, split.fit)
        reports[n] = evaluate(h, split, offsets_for(m, h, split.eval))
    print(f"{a.scale}-{seed}, {split.name}: {len(split.fit):,} fitting, {len(split.eval):,} evaluated ({time.time() - t0:.1f} s)\n")
    print(format_reports(reports))
    return 0


if __name__ == "__main__":
    sys.exit(main())
