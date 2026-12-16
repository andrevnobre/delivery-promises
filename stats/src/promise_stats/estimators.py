"""Estimators of the offset over the rate table (accuracy protocol, section 5).

An estimator is fitted on some shipments and then gives an offset, in carrier
working days, for any (service, origin, municipality). It may read only the
History it's given: never `history_truth.parquet`.
"""

from __future__ import annotations

from typing import Protocol

import numpy as np

from .history import History


class Estimator(Protocol):
    name: str

    def fit(self, h: History, idx: np.ndarray) -> None: ...

    def offset(self, h: History, idx: np.ndarray) -> np.ndarray:
        """Offset for shipments `idx`; must depend only on their (service, origin, municipality)."""
        ...


class Table:
    """T, the baseline: the deterministic rate table, offset 0."""

    name = "T"

    def fit(self, h: History, idx: np.ndarray) -> None:
        pass

    def offset(self, h: History, idx: np.ndarray) -> np.ndarray:
        return np.zeros(len(idx), dtype=np.int64)


def registry() -> dict[str, Estimator]:
    return {"T": Table()}
