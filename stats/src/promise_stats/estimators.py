"""Estimators of the offset over the rate table (accuracy protocol, section 5).

An estimator is fitted on some shipments and then gives an offset, in carrier
working days, for any (service, origin, municipality). It may read only the
History it's given: never `history_truth.parquet`.

The offset of a shipment is `actual_days − promised_days`. Every estimator here
keeps, per group of routes, a histogram of offsets (clipped to [LO, HI]) and
promises the smallest offset that covers a share `q` of it.

Groups, finest first (`LEVELS`): (service, origin, municipality), (service,
origin, state), (service, state), service.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from .history import History

LO, HI = -3, 12
BINS = HI - LO + 1
LEVELS = ("service, origin, municipality", "service, origin, state", "service, state", "service")


class Estimator(Protocol):
    name: str

    def fit(self, h: History, idx: np.ndarray) -> None: ...

    def predict(self, h: History, service: np.ndarray, origin: np.ndarray, area: np.ndarray) -> np.ndarray:
        """Offset per route, in carrier working days."""
        ...


def offsets_for(est: Estimator, h: History, idx: np.ndarray) -> np.ndarray:
    return est.predict(h, h.service[idx], h.origin[idx], h.area[idx])


def group_codes(h: History, service: np.ndarray, origin: np.ndarray, area: np.ndarray) -> list[np.ndarray]:
    """One integer code per route at each level of LEVELS."""
    s = service.astype(np.int64)
    o = origin.astype(np.int64)
    st = h.state_of_area[area].astype(np.int64)
    no, na, ns = len(h.origins), len(h.areas), len(h.states)
    return [
        (s * no + o) * na + area,
        (s * no + o) * ns + st,
        s * ns + st,
        s,
    ]


def quantile_bin(hist: np.ndarray, q: float) -> np.ndarray:
    """Smallest offset whose cumulative share reaches q, per row of a (groups × BINS) histogram."""
    total = hist.sum(axis=1, keepdims=True)
    cum = np.cumsum(hist, axis=1) / np.where(total > 0, total, 1)
    return np.argmax(cum >= q - 1e-12, axis=1) + LO


@dataclass
class _Level:
    codes: np.ndarray  # sorted unique group codes seen when fitting
    hist: np.ndarray  # (groups × BINS), counts

    def find(self, codes: np.ndarray) -> np.ndarray:
        """Row of each code, or -1 if the group had no fitting shipments."""
        i = np.searchsorted(self.codes, codes)
        i = np.minimum(i, len(self.codes) - 1)
        return np.where(self.codes[i] == codes, i, -1)

    @property
    def n(self) -> np.ndarray:
        return self.hist.sum(axis=1)


def _fit_levels(h: History, idx: np.ndarray) -> list[_Level]:
    off = np.clip(h.actual_days[idx] - h.promised_days[idx], LO, HI) - LO
    levels = []
    for codes in group_codes(h, h.service[idx], h.origin[idx], h.area[idx]):
        u, inv = np.unique(codes, return_inverse=True)
        hist = np.bincount(inv * BINS + off, minlength=len(u) * BINS).reshape(len(u), BINS)
        levels.append(_Level(u, hist))
    return levels


class Table:
    """T, the baseline: the deterministic rate table, offset 0."""

    name = "T"

    def fit(self, h: History, idx: np.ndarray) -> None:
        pass

    def predict(self, h: History, service: np.ndarray, origin: np.ndarray, area: np.ndarray) -> np.ndarray:
        return np.zeros(len(service), dtype=np.int64)


@dataclass
class Global:
    """G: one quantile of the offset per service."""

    q: float
    name: str = "G"
    _level: _Level | None = field(default=None, repr=False)

    def fit(self, h: History, idx: np.ndarray) -> None:
        self._level = _fit_levels(h, idx)[3]

    def predict(self, h: History, service: np.ndarray, origin: np.ndarray, area: np.ndarray) -> np.ndarray:
        lv = self._level
        row = lv.find(service.astype(np.int64))
        out = np.zeros(len(service), dtype=np.int64)
        ok = row >= 0
        out[ok] = quantile_bin(lv.hist, self.q)[row[ok]]
        return out


@dataclass
class BackOff:
    """H: the finest level with at least `n_min` fitting shipments gives the quantile."""

    q: float
    n_min: int
    name: str = "H"
    _levels: list[_Level] = field(default_factory=list, repr=False)

    def fit(self, h: History, idx: np.ndarray) -> None:
        self._levels = _fit_levels(h, idx)

    def predict(self, h: History, service: np.ndarray, origin: np.ndarray, area: np.ndarray) -> np.ndarray:
        out = np.zeros(len(service), dtype=np.int64)
        done = np.zeros(len(service), dtype=bool)
        for i, (lv, codes) in enumerate(zip(self._levels, group_codes(h, service, origin, area))):
            row = lv.find(codes)
            last = i == len(self._levels) - 1
            ok = ~done & (row >= 0) & ((lv.n[np.maximum(row, 0)] >= self.n_min) | last)
            out[ok] = quantile_bin(lv.hist, self.q)[row[ok]]
            done |= ok
        return out


@dataclass
class Shrinkage:
    """S: each group's offset distribution pulled toward its parent's by strength `k`.

    Top-down from service: p(group) = (counts(group) + k · p(parent)) / (n(group) + k),
    a Dirichlet prior centred on the parent. The quantile is read from the finest p.
    """

    q: float
    k: float
    name: str = "S"
    _levels: list[_Level] = field(default_factory=list, repr=False)
    _p: list[np.ndarray] = field(default_factory=list, repr=False)
    _parent: list[np.ndarray] = field(default_factory=list, repr=False)

    def fit(self, h: History, idx: np.ndarray) -> None:
        levels = _fit_levels(h, idx)
        codes = group_codes(h, h.service[idx], h.origin[idx], h.area[idx])
        # Parent row of each group, from any shipment in it.
        parent = []
        for i in range(len(levels) - 1):
            child_row = levels[i].find(codes[i])
            pr = np.empty(len(levels[i].codes), dtype=np.int64)
            pr[child_row] = levels[i + 1].find(codes[i + 1])
            parent.append(pr)
        top = levels[-1]
        p = [None] * len(levels)
        p[-1] = top.hist / top.n[:, None]
        for i in range(len(levels) - 2, -1, -1):
            lv = levels[i]
            p[i] = (lv.hist + self.k * p[i + 1][parent[i]]) / (lv.n + self.k)[:, None]
        self._levels, self._p, self._parent = levels, p, parent

    def predict(self, h: History, service: np.ndarray, origin: np.ndarray, area: np.ndarray) -> np.ndarray:
        out = np.zeros(len(service), dtype=np.int64)
        done = np.zeros(len(service), dtype=bool)
        # The finest level the route has data for; unseen groups take their nearest seen ancestor's p,
        # which is exactly the shrunk p of a group with no shipments.
        for lv, p, codes in zip(self._levels, self._p, group_codes(h, service, origin, area)):
            row = lv.find(codes)
            ok = ~done & (row >= 0)
            out[ok] = quantile_bin(p, self.q)[row[ok]]
            done |= ok
        return out


def registry() -> dict[str, Estimator]:
    """The configurations chosen on seed 7 (docs/statistical-promise.md, tuning log)."""
    return {
        "T": Table(),
        "G": Global(q=0.9125),
        "H": BackOff(q=0.85, n_min=20),
        "S": Shrinkage(q=0.8375, k=30),
    }
