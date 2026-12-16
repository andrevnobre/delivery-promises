"""Accuracy metrics of the accuracy protocol (section 4), for any offset per shipment.

An estimator gives each evaluated shipment an offset in carrier working days; the
promise is `max(floor, table transit + offset)`, replayed with the shipment's own
dispatch day and destination. Everything here compares that promised date with
what happened.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .history import History

MIN_GROUP = 200  # held-out shipments for a (service, state) group to count toward the worst group
TARGET_ON_TIME = 0.90
TARGET_WORST_GROUP = 0.80
LATENESS_BUCKETS = ("≤ −2", "−1", "0", "+1", "+2", "≥ +3")
DENSITY_BUCKETS = ("0", "1–9", "10+")


@dataclass
class Split:
    fit: np.ndarray  # shipment indexes the estimator may read
    eval: np.ndarray  # shipment indexes it's scored on
    name: str


def tuning_split(h: History) -> Split:
    """Seed 7: fit on January–March, validate on April."""
    return Split(np.flatnonzero(h.month <= 3), np.flatnonzero(h.month == 4), "fit Jan–Mar, validate Apr")


def final_split(h: History) -> Split:
    """Seed 42: fit on January–April, evaluate on May (the holdout), once."""
    return Split(np.flatnonzero(h.month <= 4), np.flatnonzero(h.month == 5), "fit Jan–Apr, evaluate May")


@dataclass
class Report:
    n: int
    on_time: float
    promise_days: float  # mean calendar days, dispatch → promised date
    transit_days: float  # mean working days of transit promised
    worst_group: float
    worst_group_name: str
    groups: int  # (service, state) groups with ≥ MIN_GROUP shipments
    lateness: dict[str, float]  # share per bucket of actual − promised, calendar days
    by_density: dict[str, tuple[int, float, float]] = field(default_factory=dict)  # bucket → (n, on time, promise days)

    @property
    def passes(self) -> bool:
        return self.on_time >= TARGET_ON_TIME and self.worst_group >= TARGET_WORST_GROUP


def route_counts(h: History, idx: np.ndarray) -> dict[tuple[int, int, int], int]:
    """Shipments per (service, origin, municipality) among `idx`."""
    k = _route_code(h, idx)
    u, c = np.unique(k, return_counts=True)
    return dict(zip(u.tolist(), c.tolist()))


def _route_code(h: History, idx: np.ndarray) -> np.ndarray:
    return (h.service[idx].astype(np.int64) * len(h.origins) + h.origin[idx]) * len(h.areas) + h.area[idx]


def promised_transit(h: History, idx: np.ndarray, offset: np.ndarray) -> np.ndarray:
    return np.maximum(h.floor(idx), h.promised_days[idx] + offset)


def evaluate(h: History, split: Split, offset: np.ndarray) -> Report:
    """Score offsets given for every shipment of `split.eval`, in that order."""
    idx = split.eval
    if len(offset) != len(idx):
        raise ValueError("one offset per evaluated shipment")
    transit = promised_transit(h, idx, np.asarray(offset, dtype=np.int64))
    promised = h.deliver(idx, transit)
    late_by = (h.actual_date[idx] - promised).astype(np.int64)
    on_time = late_by <= 0
    length = (promised - h.dispatch[idx]).astype(np.int64)

    # Worst (service, state) group.
    g = h.service[idx].astype(np.int64) * len(h.states) + h.state[idx]
    u, inv, cnt = np.unique(g, return_inverse=True, return_counts=True)
    rate = np.bincount(inv, weights=on_time) / cnt
    big = cnt >= MIN_GROUP
    if big.any():
        w = np.flatnonzero(big)[np.argmin(rate[big])]
        worst, wcode = float(rate[w]), int(u[w])
        worst_name = f"{h.services[wcode // len(h.states)]}/{h.states[wcode % len(h.states)]}"
    else:
        worst, worst_name = float("nan"), "-"

    bucket = np.clip(late_by, -2, 3) + 2
    lateness = dict(zip(LATENESS_BUCKETS, (np.bincount(bucket, minlength=6) / len(idx)).tolist()))

    # By how many fitting shipments the route had.
    counts = route_counts(h, split.fit)
    rc = _route_code(h, idx)
    n_fit = np.array([counts.get(c, 0) for c in rc.tolist()])
    dens = np.where(n_fit == 0, 0, np.where(n_fit < 10, 1, 2))
    by_density = {}
    for b, name in enumerate(DENSITY_BUCKETS):
        m = dens == b
        if m.any():
            by_density[name] = (int(m.sum()), float(on_time[m].mean()), float(length[m].mean()))

    return Report(
        n=len(idx),
        on_time=float(on_time.mean()),
        promise_days=float(length.mean()),
        transit_days=float(transit.mean()),
        worst_group=worst,
        worst_group_name=worst_name,
        groups=int(big.sum()),
        lateness=lateness,
        by_density=by_density,
    )


def format_reports(reports: dict[str, Report]) -> str:
    """Markdown tables, one row per estimator."""
    lines = [
        "| Estimator | Shipments | On time | Promise (days) | Transit (working days) | Worst group | Passes |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for name, r in reports.items():
        lines.append(
            f"| {name} | {r.n:,} | {r.on_time:.1%} | {r.promise_days:.2f} | {r.transit_days:.2f} "
            f"| {r.worst_group:.1%} ({r.worst_group_name}) | {'yes' if r.passes else 'no'} |"
        )
    lines += ["", "| Estimator | " + " | ".join(LATENESS_BUCKETS) + " |", "|---|" + "---:|" * 6]
    for name, r in reports.items():
        lines.append(f"| {name} | " + " | ".join(f"{r.lateness[b]:.1%}" for b in LATENESS_BUCKETS) + " |")
    lines += ["", "| Estimator | " + " | ".join(f"{b} fitting shipments" for b in DENSITY_BUCKETS) + " |", "|---|" + "---|" * 3]
    for name, r in reports.items():
        cells = []
        for b in DENSITY_BUCKETS:
            n, ot, pl = r.by_density.get(b, (0, float("nan"), float("nan")))
            cells.append(f"{n:,}: {ot:.1%}, {pl:.2f} d")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)
