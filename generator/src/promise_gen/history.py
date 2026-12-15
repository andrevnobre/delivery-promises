"""#12: synthetic delivery history, for the statistical promise (Phase 4).

Each shipment follows a real route of the dataset: an origin, a service with a
rate table from it, and a destination drawn by population. Its dispatch day is
a working day of the service. Then:

    actual transit = promised transit + route bias + remote extra + noise + late tail

- route bias, per (service, origin, destination state): -1 (15%), 0 (65%), +1 (15%), +2 (5%);
  same-day services: 0 (90%) or +1 (10%);
- remote extra: +1 for 30% of small towns (under 50k people) in the North;
- noise: -1 (10%), 0 (82%), +1 (8%);
- late tail: with a probability drawn per route (2% to 15%), 1 + Geometric(0.5) extra days;
- never below 0 for same-day services, never below 1 for the others.

Dates follow the spec: transit counts the service's working days (no national
holidays), and a delivery on a holiday at the destination moves to the next
working day that isn't one. Training period: January to April 2027; held-out
period: May 2027. The true bias and late probability of each route are written
to a separate file, for debugging only: an estimator must not read it.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from promise_ref.dataset import WEEKDAYS

from .carriers import NORTH
from .catalog import _rng
from .sources import Municipality

SHIPMENTS = {"S": 100_000, "M": 1_000_000, "L": 5_000_000}
TRAIN = (date(2027, 1, 1), date(2027, 4, 30))
HOLDOUT = (date(2027, 5, 1), date(2027, 5, 31))
ORIGIN_WEIGHT = {"dc": 10.0, "store": 2.0, "seller": 1.0}


def _weekmask(days: list[str]) -> str:
    return "".join("1" if d in days else "0" for d in WEEKDAYS)


def _working_days(start: date, end: date, mask: str, holidays: np.ndarray) -> np.ndarray:
    days = np.arange(np.datetime64(start, "D"), np.datetime64(end, "D") + np.timedelta64(1, "D"))
    return days[np.is_busday(days, weekmask=mask, holidays=holidays)]


def generate_history(out: Path, scale: str, seed: int, municipalities: list[Municipality]) -> dict[str, int]:
    rng = _rng(seed, "history")
    n = SHIPMENTS[scale]

    # Inputs, read back from the files just written.
    locs = pq.read_table(out / "locations.parquet").to_pydict()
    svcs = pq.read_table(out / "services.parquet").to_pydict()
    areas = pq.read_table(out / "areas.parquet").to_pydict()
    ar = pq.read_table(out / "area_ranges.parquet").to_pydict()
    hol = pq.read_table(out / "holidays.parquet").to_pydict()
    rest = pq.read_table(out / "restricted.parquet").to_pydict()
    # Transit is the same for every weight band of a range: keep the first band.
    rr = pq.read_table(out / "rate_rows.parquet", filters=[("weight_min", "=", 0)]).to_pydict()

    town = {m.ibge_code: m for m in municipalities}
    parent = dict(zip(areas["id"], areas["parent"]))
    national = np.array([d for d, a in zip(hol["date"], hol["area"]) if a == "BR"], dtype="datetime64[D]")
    area_ids = sorted(town)
    area_idx = {a: i for i, a in enumerate(area_ids)}
    state_of_area = np.array([town[a].state for a in area_ids])
    # A holiday at a leaf: attached to the leaf or its state (national ones are in `national`).
    hol_at: dict[str, set] = {}
    for d, a in zip(hol["date"], hol["area"]):
        hol_at.setdefault(a, set()).add(np.datetime64(d, "D"))
    leaf_holidays = {a: hol_at.get(a, set()) | hol_at.get(parent[a], set()) for a in area_ids}

    # Destinations by population; a key uniformly inside the area's ranges, weighted by range size.
    pop = np.array([town[a].population or 1 for a in area_ids], dtype=float)
    dest = rng.choice(len(area_ids), size=n, p=pop / pop.sum())
    r_area = np.array([area_idx[a] for a in ar["area"]])
    r_start, r_end = np.array(ar["key_start"]), np.array(ar["key_end"])
    order = np.lexsort((r_start, r_area))
    r_area, r_start, r_end = r_area[order], r_start[order], r_end[order]
    first = np.searchsorted(r_area, np.arange(len(area_ids)))
    count = np.bincount(r_area, minlength=len(area_ids))
    pick = first[dest] + (rng.random(n) * count[dest]).astype(np.int64)
    key = r_start[pick] + (rng.random(n) * (r_end[pick] - r_start[pick] + 1)).astype(np.int64)

    # Origins by kind.
    kinds = np.array(locs["kind"])
    w = np.array([ORIGIN_WEIGHT[k] for k in kinds])
    origin = rng.choice(len(kinds), size=n, p=w / w.sum())

    # Restricted ranges per service, for a vectorized membership test.
    restricted: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for s in svcs["id"]:
        rs = sorted((a, b) for x, a, b in zip(rest["service"], rest["key_start"], rest["key_end"]) if x == s)
        restricted[s] = (np.array([a for a, _ in rs], dtype=np.int64), np.array([b for _, b in rs], dtype=np.int64))

    def is_restricted(s: str, keys: np.ndarray) -> np.ndarray:
        starts, ends = restricted[s]
        if not len(starts):
            return np.zeros(len(keys), bool)
        i = np.searchsorted(starts, keys, side="right") - 1
        return (i >= 0) & (keys <= ends[np.maximum(i, 0)])

    # For each shipment, every (service, transit) its origin can use for its key; then pick one at random.
    # Sort once by (service, origin, key) and cut at the boundaries: one pass, not one mask per table.
    tables: dict[tuple[str, str], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    rr_s, rr_o = np.array(rr["service"]), np.array(rr["origin"])
    rr_ks, rr_ke, rr_t = np.array(rr["key_start"]), np.array(rr["key_end"]), np.array(rr["transit_days"])
    order = np.lexsort((rr_ks, rr_o, rr_s))
    rr_s, rr_o, rr_ks, rr_ke, rr_t = rr_s[order], rr_o[order], rr_ks[order], rr_ke[order], rr_t[order]
    cuts = np.flatnonzero((rr_s[1:] != rr_s[:-1]) | (rr_o[1:] != rr_o[:-1])) + 1
    for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(rr_s)]):
        tables[(str(rr_s[a]), str(rr_o[a]))] = (rr_ks[a:b], rr_ke[a:b], rr_t[a:b])

    service_idx = np.full(n, -1)
    transit = np.zeros(n, dtype=np.int64)
    best_draw = np.full(n, -1.0)
    svc_index = {s: i for i, s in enumerate(svcs["id"])}
    loc_ids = locs["id"]
    for o_i, o in enumerate(loc_ids):
        sel = np.flatnonzero(origin == o_i)
        if not len(sel):
            continue
        for s in svcs["id"]:
            if (s, o) not in tables:
                continue
            ks, ke, td = tables[(s, o)]
            k = key[sel]
            i = np.searchsorted(ks, k, side="right") - 1
            ok = (i >= 0) & (k <= ke[np.maximum(i, 0)]) & ~is_restricted(s, k)
            draw = rng.random(len(sel))
            better = ok & (draw > best_draw[sel])  # uniform choice among usable services
            hit = sel[better]
            service_idx[hit] = svc_index[s]
            transit[hit] = td[np.maximum(i, 0)][better]
            best_draw[hit] = draw[better]
    keep = service_idx >= 0  # shipments with no usable service are dropped
    dest, key, origin, service_idx, transit = dest[keep], key[keep], origin[keep], service_idx[keep], transit[keep]
    n = int(keep.sum())

    # Dispatch day: a working day of the service, uniform over the whole period.
    masks = [_weekmask(d) for d in svcs["working_weekdays"]]
    dispatch = np.empty(n, dtype="datetime64[D]")
    for si, mask in enumerate(masks):
        sel = np.flatnonzero(service_idx == si)
        days = _working_days(TRAIN[0], HOLDOUT[1], mask, national)
        dispatch[sel] = days[rng.integers(0, len(days), len(sel))]

    # Route effects, drawn once per (service, origin, destination state).
    route = (service_idx * len(loc_ids) + origin) * 64 + np.unique(state_of_area, return_inverse=True)[1][dest]
    routes, route_of = np.unique(route, return_inverse=True)
    same_day = np.array([m == "same_day" for m in svcs["method"]])
    route_svc = routes // 64 // len(loc_ids)
    bias = rng.choice([-1, 0, 1, 2], size=len(routes), p=[0.15, 0.65, 0.15, 0.05])
    bias[same_day[route_svc]] = rng.choice([0, 1], size=int(same_day[route_svc].sum()), p=[0.9, 0.1])
    p_late = rng.uniform(0.02, 0.15, len(routes))

    remote = np.array([town[a].state in NORTH and (town[a].population or 0) < 50_000 for a in area_ids])
    remote_extra = (remote & (rng.random(len(area_ids)) < 0.3)).astype(np.int64)

    noise = rng.choice([-1, 0, 1], size=n, p=[0.10, 0.82, 0.08])
    late = np.where(rng.random(n) < p_late[route_of], rng.geometric(0.5, n), 0)
    floor = np.where(same_day[service_idx], 0, 1)
    actual = np.maximum(floor, transit + bias[route_of] + remote_extra[dest] + noise + late)

    # Dates: count the service's working days, then move off holidays at the destination.
    def deliver(days_after: np.ndarray) -> np.ndarray:
        out = np.empty(n, dtype="datetime64[D]")
        for si, mask in enumerate(masks):
            sel = np.flatnonzero(service_idx == si)
            out[sel] = np.busday_offset(dispatch[sel], days_after[sel], roll="forward", weekmask=mask, holidays=national)
        while True:
            on_holiday = np.array([d in leaf_holidays[area_ids[a]] for d, a in zip(out, dest)])
            if not on_holiday.any():
                return out
            for si, mask in enumerate(masks):
                sel = np.flatnonzero(on_holiday & (service_idx == si))
                out[sel] = np.busday_offset(out[sel], 1, roll="forward", weekmask=mask, holidays=national)

    promised_date = deliver(transit)
    actual_date = deliver(actual)
    period = np.where(dispatch >= np.datetime64(HOLDOUT[0]), "holdout", "train")

    order = np.lexsort((origin, dispatch))
    svc_ids = pa.array(svcs["id"])
    pq.write_table(
        pa.table(
            {
                "service": svc_ids.take(pa.array(service_idx[order])),
                "origin": pa.array(loc_ids).take(pa.array(origin[order])),
                "dest_area": pa.array(area_ids).take(pa.array(dest[order])),
                "dest_key": key[order],
                "dispatch_date": dispatch[order],
                "promised_days": transit[order],
                "promised_date": promised_date[order],
                "actual_date": actual_date[order],
                "actual_days": actual[order],
                "period": period[order],
            }
        ),
        out / "delivery_history.parquet",
        compression="zstd",
    )
    states = np.unique(state_of_area)
    pq.write_table(
        pa.table(
            {
                "service": svc_ids.take(pa.array(route_svc)),
                "origin": pa.array(loc_ids).take(pa.array(routes // 64 % len(loc_ids))),
                "dest_state": pa.array(states[routes % 64]),
                "bias_days": bias,
                "late_probability": p_late,
            }
        ),
        out / "history_truth.parquet",
        compression="zstd",
    )
    return {
        "shipments": n,
        "shipments_train": int((period == "train").sum()),
        "shipments_holdout": int((period == "holdout").sum()),
        "history_routes": len(routes),
    }
