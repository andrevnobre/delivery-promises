"""The ceiling (accuracy protocol, section 7): an estimator that knows how the history was made.

It reads `history_truth.parquet` (each route's true bias and late probability) and
the generator's rules (data card, "Delivery history"), and takes the exact quantile
of each shipment's offset distribution:

    offset = bias + remote extra + noise + late tail

Remote extra is drawn per municipality, which the truth file doesn't record, so the
ceiling knows only its distribution (+1 with probability 0.3 for towns under 50k
people in the North). For the report only: it doesn't compete.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from promise_gen.carriers import NORTH
from promise_gen.sources import load_municipalities

from .estimators import BINS, LO, quantile_bin
from .history import ROOT, History

NOISE = {-1: 0.10, 0: 0.82, 1: 0.08}
REMOTE_P = 0.3
LATE_MAX = 20


def _distribution(bias: int, p_late: float, remote: bool) -> np.ndarray:
    """P(offset) over LO … HI (the last bin holds everything above)."""
    late = np.zeros(LATE_MAX + 1)
    late[0] = 1 - p_late
    g = np.arange(1, LATE_MAX + 1)
    late[1:] = p_late * 0.5**g
    noise = np.zeros(3)
    for k, v in NOISE.items():
        noise[k + 1] = v
    d = np.convolve(noise, late)  # support −1 … LATE_MAX + 1
    lo = -1 + bias
    if remote:
        d = np.convolve(d, [1 - REMOTE_P, REMOTE_P])
    out = np.zeros(BINS)
    for i, p in enumerate(d):
        out[min(max(lo + i, LO), LO + BINS - 1) - LO] += p
    return out


@dataclass
class Ceiling:
    q: float
    directory: Path
    name: str = "ceiling"
    _p: dict = field(default_factory=dict, repr=False)
    _remote: np.ndarray | None = field(default=None, repr=False)

    def fit(self, h: History, idx: np.ndarray) -> None:
        t = pq.read_table(self.directory / "history_truth.parquet").to_pydict()
        s_idx = {s: i for i, s in enumerate(h.services)}
        o_idx = {o: i for i, o in enumerate(h.origins)}
        st_idx = {s: i for i, s in enumerate(h.states)}
        self._truth = {
            (s_idx[s], o_idx[o], st_idx[st]): (b, p)
            for s, o, st, b, p in zip(t["service"], t["origin"], t["dest_state"], t["bias_days"], t["late_probability"])
        }
        towns = {m.ibge_code: m for m in load_municipalities(ROOT / "data" / "raw")}
        self._remote = np.array(
            [towns[a].state in NORTH and (towns[a].population or 0) < 50_000 for a in h.areas]
        )

    def predict(self, h: History, service: np.ndarray, origin: np.ndarray, area: np.ndarray) -> np.ndarray:
        state = h.state_of_area[area]
        remote = self._remote[area]
        keys = list(zip(service.tolist(), origin.tolist(), state.tolist(), remote.tolist()))
        uniq = sorted(set(keys))
        rows = {}
        hist = np.zeros((len(uniq), BINS))
        for i, (s, o, st, r) in enumerate(uniq):
            b, p = self._truth.get((s, o, st), (0, 0.0))
            hist[i] = _distribution(b, p, r)
            rows[(s, o, st, r)] = i
        q = quantile_bin(hist, self.q)
        return np.array([q[rows[k]] for k in keys], dtype=np.int64)
