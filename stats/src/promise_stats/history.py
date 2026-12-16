"""Delivery history as numpy arrays, and the delivery date arithmetic replayed on it.

A shipment is replayed with its own dispatch day, service, origin and destination:
transit counts the service's working days (national holidays off), then a delivery
on a holiday at the destination (its municipality or its state) moves to the next
working day of the service. The same rules the generator used (data card, "Delivery
history"), so replaying the table's own transit gives back `promised_date` exactly.

Seed 42 is the measurement seed (accuracy protocol, section 3): its May holdout is
loaded only with `final=True`, and seed 42 can't be loaded for tuning at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq

from promise_ref.dataset import WEEKDAYS

ROOT = Path(__file__).resolve().parents[3]
GENERATED = ROOT / "data" / "generated"
MEASUREMENT_SEED = 42


def _weekmask(days: list[str]) -> str:
    return "".join("1" if d in days else "0" for d in WEEKDAYS)


@dataclass
class History:
    """One dataset's shipments, as parallel arrays; ids are indexes into the lists."""

    services: list[str]
    same_day: np.ndarray  # per service
    masks: list[str]  # per service, numpy weekmask
    origins: list[str]
    areas: list[str]  # municipalities, sorted
    states: list[str]
    state_of_area: np.ndarray
    national: np.ndarray  # datetime64[D]
    holiday_codes: np.ndarray  # sorted area * 2**20 + day number, municipality and state holidays per municipality

    service: np.ndarray
    origin: np.ndarray
    area: np.ndarray
    key: np.ndarray
    dispatch: np.ndarray  # datetime64[D]
    month: np.ndarray
    promised_days: np.ndarray
    promised_date: np.ndarray
    actual_days: np.ndarray
    actual_date: np.ndarray

    @property
    def state(self) -> np.ndarray:
        return self.state_of_area[self.area]

    def __len__(self) -> int:
        return len(self.service)

    def floor(self, sel: np.ndarray | slice = slice(None)) -> np.ndarray:
        """Lowest transit for each shipment: 0 for same-day services, 1 for the others."""
        return np.where(self.same_day[self.service[sel]], 0, 1)

    def deliver(self, sel: np.ndarray, transit: np.ndarray) -> np.ndarray:
        """Delivery dates for shipments `sel` (indexes) with the given transit days."""
        out = np.empty(len(sel), dtype="datetime64[D]")
        svc = self.service[sel]
        start = self.dispatch[sel]
        for si, mask in enumerate(self.masks):
            m = svc == si
            out[m] = np.busday_offset(start[m], transit[m], roll="forward", weekmask=mask, holidays=self.national)
        area = self.area[sel]
        while True:
            hit = self._on_holiday(area, out)
            if not hit.any():
                return out
            for si, mask in enumerate(self.masks):
                m = hit & (svc == si)
                out[m] = np.busday_offset(out[m], 1, roll="forward", weekmask=mask, holidays=self.national)

    def _on_holiday(self, area: np.ndarray, day: np.ndarray) -> np.ndarray:
        code = area.astype(np.int64) * 2**20 + day.astype(np.int64)
        i = np.searchsorted(self.holiday_codes, code)
        i = np.minimum(i, len(self.holiday_codes) - 1)
        return self.holiday_codes[i] == code


def dataset_dir(scale: str, seed: int) -> Path:
    return GENERATED / f"{scale}-{seed}"


def load(scale: str, seed: int, *, final: bool = False, root: Path | None = None) -> History:
    """Load a dataset's history. Tuning (seed 7): the `train` period only. Final: seed 42, everything."""
    if seed == MEASUREMENT_SEED and not final:
        raise ValueError("seed 42 is the measurement seed: load it with final=True (accuracy protocol, section 3)")
    if final and seed != MEASUREMENT_SEED:
        raise ValueError("final=True is for seed 42 only")
    d = root or dataset_dir(scale, seed)
    return load_dir(d, holdout=final)


def load_dir(d: Path, *, holdout: bool) -> History:
    svcs = pq.read_table(d / "services.parquet").to_pydict()
    areas = pq.read_table(d / "areas.parquet").to_pydict()
    hol = pq.read_table(d / "holidays.parquet").to_pydict()
    locs = pq.read_table(d / "locations.parquet").to_pydict()
    t = pq.read_table(d / "delivery_history.parquet")
    if not holdout:
        t = t.filter(pc.equal(t["period"], "train"))

    parent = dict(zip(areas["id"], areas["parent"]))
    children = {a for a in areas["id"] if parent[a]} - set(parent.values())
    leaf_ids = sorted(children)
    leaf_idx = {a: i for i, a in enumerate(leaf_ids)}
    states = sorted({parent[a] for a in leaf_ids})
    state_idx = {s: i for i, s in enumerate(states)}
    state_of_area = np.array([state_idx[parent[a]] for a in leaf_ids])

    national = np.array(sorted(d_ for d_, a in zip(hol["date"], hol["area"]) if a == "BR"), dtype="datetime64[D]")
    by_area: dict[str, list] = {}
    for d_, a in zip(hol["date"], hol["area"]):
        by_area.setdefault(a, []).append(np.datetime64(d_, "D").astype(np.int64))
    codes = []
    for a, i in leaf_idx.items():
        for day in by_area.get(a, []) + by_area.get(parent[a], []):
            codes.append(i * 2**20 + int(day))
    holiday_codes = np.unique(np.array(codes, dtype=np.int64))

    service_ids = list(svcs["id"])
    origin_ids = list(locs["id"])

    # Dictionary-encode first: one Python lookup per distinct value, not per row.
    def idx(col: str, ids: list[str]) -> np.ndarray:
        lookup = {v: i for i, v in enumerate(ids)}
        enc = pc.dictionary_encode(t[col]).combine_chunks()
        codes = np.array([lookup[v] for v in enc.dictionary.to_pylist()], dtype=np.int32)
        return codes[enc.indices.to_numpy(zero_copy_only=False)]

    dispatch = t["dispatch_date"].to_numpy().astype("datetime64[D]")
    return History(
        services=service_ids,
        same_day=np.array([m == "same_day" for m in svcs["method"]]),
        masks=[_weekmask(w) for w in svcs["working_weekdays"]],
        origins=origin_ids,
        areas=leaf_ids,
        states=states,
        state_of_area=state_of_area,
        national=national,
        holiday_codes=holiday_codes,
        service=idx("service", service_ids),
        origin=idx("origin", origin_ids),
        area=idx("dest_area", leaf_ids),
        key=t["dest_key"].to_numpy(),
        dispatch=dispatch,
        month=dispatch.astype("datetime64[M]").astype(np.int64) % 12 + 1,
        promised_days=t["promised_days"].to_numpy(),
        promised_date=t["promised_date"].to_numpy().astype("datetime64[D]"),
        actual_days=t["actual_days"].to_numpy(),
        actual_date=t["actual_date"].to_numpy().astype("datetime64[D]"),
    )
