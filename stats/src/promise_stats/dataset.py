"""#33: the statistical dataset, a copy of a dataset whose rate tables carry learned transit.

Every row's transit becomes `max(floor, transit + offset)`, with the offset of the
municipality its keys fall in. A row whose key range spans municipalities with
different offsets is split at their boundaries; neighbours with the same offset
stay one row. Keys that belong to no municipality (gaps between area ranges) go
with the piece that follows them, or the last piece at the end of a range: they
are never a destination, so any choice is valid as long as the ranges still tile
the original row.

Everything else is shared with the source dataset (symlinked), so the query
side reads it with no code change: that's the whole point of "the same table".
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .estimators import Estimator
from .history import History


def _area_ranges(d: Path, h: History) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = pq.read_table(d / "area_ranges.parquet").to_pydict()
    idx = {a: i for i, a in enumerate(h.areas)}
    s = np.array(t["key_start"], dtype=np.int64)
    e = np.array(t["key_end"], dtype=np.int64)
    a = np.array([idx[x] for x in t["area"]], dtype=np.int32)
    o = np.argsort(s)
    return s[o], e[o], a[o]


def learned_rates(d: Path, h: History, est: Estimator) -> pa.Table:
    """rate_rows.parquet of `d` with learned transit; same schema, same order (service, origin, key, weight)."""
    rr = pq.read_table(d / "rate_rows.parquet")
    svc_idx = {s: i for i, s in enumerate(h.services)}
    org_idx = {o: i for i, o in enumerate(h.origins)}
    service = np.array([svc_idx[s] for s in rr["service"].to_pylist()], dtype=np.int32)
    origin = np.array([org_idx[o] for o in rr["origin"].to_pylist()], dtype=np.int32)
    ks, ke = rr["key_start"].to_numpy(), rr["key_end"].to_numpy()
    wmin, wmax = rr["weight_min"].to_numpy(), rr["weight_max"].to_numpy()
    price, transit = rr["price"].to_numpy(), rr["transit_days"].to_numpy()

    # Distinct ranges: (service, origin, key_start, key_end); each original row points to one.
    order = np.lexsort((wmin, ks, origin, service))
    service, origin, ks, ke, wmin, wmax, price, transit = (
        x[order] for x in (service, origin, ks, ke, wmin, wmax, price, transit)
    )
    new_range = np.r_[True, (service[1:] != service[:-1]) | (origin[1:] != origin[:-1]) | (ks[1:] != ks[:-1])]
    range_of_row = np.cumsum(new_range) - 1
    r = np.flatnonzero(new_range)
    r_svc, r_org, r_ks, r_ke = service[r], origin[r], ks[r], ke[r]

    # Pieces: each range cut by the municipalities it overlaps.
    a_s, a_e, a_area = _area_ranges(d, h)
    lo = np.searchsorted(a_e, r_ks, side="left")  # first area range ending at or after the range's start
    hi = np.searchsorted(a_s, r_ke, side="right")  # past the last starting at or before its end
    count = np.maximum(hi - lo, 0)
    empty = count == 0  # a range in a gap: one piece, offset 0
    count = np.where(empty, 1, count)
    piece_range = np.repeat(np.arange(len(r)), count)
    first = np.r_[0, np.cumsum(count)[:-1]]
    j = lo[piece_range] + (np.arange(len(piece_range)) - first[piece_range])
    j = np.minimum(j, len(a_s) - 1)
    p_area = a_area[j]
    off = est.predict(h, r_svc[piece_range], r_org[piece_range], p_area).astype(np.int64)
    off[empty[piece_range]] = 0
    p_end = np.minimum(a_e[j], r_ke[piece_range])
    last = np.r_[first[1:], len(piece_range)] - 1
    p_end[last] = r_ke  # the last piece runs to the range's end

    # Merge neighbours with equal offsets: keep a piece's end only where the next differs or the range ends.
    keep = np.ones(len(piece_range), dtype=bool)
    keep[:-1] = (off[:-1] != off[1:]) | (piece_range[:-1] != piece_range[1:])
    m_range, m_end, m_off = piece_range[keep], p_end[keep], off[keep]
    m_start = np.empty_like(m_end)
    starts_range = np.r_[True, m_range[1:] != m_range[:-1]]
    m_start[starts_range] = r_ks[m_range[starts_range]]
    m_start[~starts_range] = m_end[np.flatnonzero(~starts_range) - 1] + 1

    # Rows: every sub-range × the weight bands of its range.
    bands_first = np.searchsorted(range_of_row, np.arange(len(r)))
    bands_count = np.bincount(range_of_row, minlength=len(r))
    reps = bands_count[m_range]
    sub = np.repeat(np.arange(len(m_range)), reps)
    within = np.arange(len(sub)) - np.repeat(np.r_[0, np.cumsum(reps)[:-1]], reps)
    row = bands_first[m_range[sub]] + within
    floor = np.where(h.same_day[service[row]], 0, 1)
    return pa.table(
        {
            "service": pa.array(h.services).take(pa.array(service[row])),
            "origin": pa.array(h.origins).take(pa.array(origin[row])),
            "key_start": m_start[sub],
            "key_end": m_end[sub],
            "weight_min": wmin[row],
            "weight_max": wmax[row],
            "price": price[row],
            "transit_days": np.maximum(floor, transit[row] + m_off[sub]),
        },
        schema=rr.schema,
    )


def write_statistical(src: Path, dst: Path, h: History, est: Estimator, fitted_on: str) -> dict:
    """dst = src with rate_rows.parquet replaced; other files symlinked. Returns the manifest."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    table = learned_rates(src, h, est)
    pq.write_table(table, dst / "rate_rows.parquet", compression="zstd")
    for f in sorted(src.iterdir()):
        if f.name not in ("rate_rows.parquet", "manifest.json"):
            os.symlink(os.path.relpath(f, dst), dst / f.name)
    m = json.loads((src / "manifest.json").read_text())
    m["counts"]["rate_rows"] = table.num_rows
    m["files"]["rate_rows.parquet"] = hashlib.sha256((dst / "rate_rows.parquet").read_bytes()).hexdigest()
    m["promise"] = {"kind": "statistical", "estimator": repr(est), "fitted_on": fitted_on, "source": src.name}
    (dst / "manifest.json").write_text(json.dumps(m, indent=2) + "\n")
    return m


def check(dst: Path, h: History, est: Estimator, idx: np.ndarray) -> int:
    """Shipments `idx` looked up in the new table: transit must be max(floor, table + offset). Returns mismatches."""
    rr = pq.read_table(dst / "rate_rows.parquet", filters=[("weight_min", "=", 0)])
    svc_idx = {s: i for i, s in enumerate(h.services)}
    org_idx = {o: i for i, o in enumerate(h.origins)}
    s = np.array([svc_idx[x] for x in rr["service"].to_pylist()], dtype=np.int64)
    o = np.array([org_idx[x] for x in rr["origin"].to_pylist()], dtype=np.int64)
    ks, ke, td = rr["key_start"].to_numpy(), rr["key_end"].to_numpy(), rr["transit_days"].to_numpy()
    # One sorted key space: (service, origin) in the high bits.
    shift = np.int64(2**34)
    base = (s * len(h.origins) + o) * shift
    order = np.argsort(base + ks)
    gs, ge, td = (base + ks)[order], (base + ke)[order], td[order]
    q = (h.service[idx].astype(np.int64) * len(h.origins) + h.origin[idx]) * shift + h.key[idx]
    i = np.searchsorted(gs, q, side="right") - 1
    found = (i >= 0) & (q <= ge[np.maximum(i, 0)])
    want = np.maximum(h.floor(idx), h.promised_days[idx] + est.predict(h, h.service[idx], h.origin[idx], h.area[idx]))
    return int((~found).sum() + (found & (td[np.maximum(i, 0)] != want)).sum())
