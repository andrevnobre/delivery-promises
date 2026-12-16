"""Grid search on seed 7 (accuracy protocol, section 3): every configuration, validated on April."""

from __future__ import annotations

import itertools

from .estimators import BackOff, Global, Shrinkage, offsets_for
from .evaluate import Report, evaluate, tuning_split
from .history import History

QS = [round(0.70 + 0.0125 * i, 4) for i in range(21)]  # 0.70 … 0.95
N_MIN = [5, 10, 20, 30, 50, 100, 200]
K = [1, 3, 10, 30, 100, 300]


def grid() -> list:
    out = [Global(q=q) for q in QS]
    out += [BackOff(q=q, n_min=n) for q, n in itertools.product(QS, N_MIN)]
    out += [Shrinkage(q=q, k=k) for q, k in itertools.product(QS, K)]
    return out


def label(est) -> str:
    if isinstance(est, Global):
        return f"G q={est.q}"
    if isinstance(est, BackOff):
        return f"H q={est.q} n_min={est.n_min}"
    return f"S q={est.q} k={est.k}"


def run(h: History) -> list[tuple[str, Report]]:
    split = tuning_split(h)
    rows = []
    for est in grid():
        est.fit(h, split.fit)
        rows.append((label(est), evaluate(h, split, offsets_for(est, h, split.eval))))
    return rows
