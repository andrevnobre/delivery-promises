"""Postal zones: split the postal key space where nothing a promise depends on changes.

Two keys are in the same zone when every query gives them the same answer. That
holds when, at both keys:

- every rate table offers the same rows (same weight bands, prices and transit
  days), ignoring services whose restricted ranges cover the key, and
- (optionally) the destination area has the same time zone and the same set of
  holidays.

The second condition can be left out: a query has a single destination, so a
candidate can apply the destination's time zone and holidays at query time.
`include_area` controls it, so both variants can be measured.

The oracle never uses zones. This module is the reference for the zoning step
that the fast candidates do, and it is checked against a brute-force signature
in the tests.
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from .dataset import Dataset

# What a key "sees" in one rate table: the bands of every row covering it,
# as sorted (weight_min, weight_max, price, transit_days).
Band = tuple[int, int, int, int]
TableView = tuple[str, str, tuple[Band, ...]]  # (service, origin, bands)
AreaClass = tuple[str, frozenset[date]]  # (time zone, holidays at the leaf)
Signature = tuple[AreaClass | None, frozenset[TableView]]


@dataclass
class ZoneMap:
    starts: list[int]  # interval start keys, sorted
    ends: list[int]  # interval end keys, inclusive
    zone_of_interval: list[int]
    signatures: list[Signature]  # by zone id
    stats: dict[str, int] = field(default_factory=dict)

    def zone_of(self, key: int) -> int | None:
        """Zone id of a key, or None if the key is in no area."""
        i = bisect.bisect_right(self.starts, key) - 1
        if i >= 0 and key <= self.ends[i]:
            return self.zone_of_interval[i]
        return None

    def intervals(self, zone: int) -> list[tuple[int, int]]:
        return [(s, e) for s, e, z in zip(self.starts, self.ends, self.zone_of_interval) if z == zone]


def area_class(ds: Dataset, leaf: str) -> AreaClass:
    return (ds.tree.time_zone(leaf).key, ds.holidays.dates_at(leaf))


def signature_at(ds: Dataset, key: int, include_area: bool = True) -> Signature | None:
    """Brute force, by scanning everything. Used to check build_zones."""
    leaf = ds.tree.leaf_for_key(key)
    if leaf is None:
        return None
    restricted = {s.id for s in ds.services.values() if any(key in r for r in s.restricted)}
    views = []
    for t in ds.tables.values():
        if t.service in restricted:
            continue
        bands = tuple(sorted((r.weight_min, r.weight_max, r.price, r.transit_days) for r in t.rows if key in r.keys))
        if bands:
            views.append((t.service, t.origin, bands))
    return (area_class(ds, leaf) if include_area else None, frozenset(views))


def build_zones(ds: Dataset, include_area: bool = True) -> ZoneMap:
    """Sweep over every range boundary, keeping what is active at each point.

    Per rate table, the multiset of bands covering the current point is kept and
    only re-read for tables touched at that point, so the cost grows with the
    number of boundaries, not with (intervals × rows).
    """
    # Events at each point: ranges that start there (+1) and ranges that ended just before (-1).
    events: dict[int, list[tuple[int, str, object]]] = defaultdict(list)

    def add(start: int, end: int, kind: str, item: object) -> None:
        events[start].append((+1, kind, item))
        events[end + 1].append((-1, kind, item))

    for area in ds.tree.areas.values():
        for r in area.postal_ranges:
            add(r.start, r.end, "area", area.id)
    for svc in ds.services.values():
        for r in svc.restricted:
            add(r.start, r.end, "restricted", svc.id)
    tables = list(ds.tables.values())
    for i, t in enumerate(tables):
        for r in t.rows:
            add(r.keys.start, r.keys.end, "row", (i, (r.weight_min, r.weight_max, r.price, r.transit_days)))

    interned: dict[object, object] = {}

    def intern(x):
        return interned.setdefault(x, x)

    areas_active: dict[str, int] = defaultdict(int)
    restricted_active: dict[str, int] = defaultdict(int)
    bands_active: list[dict[Band, int]] = [defaultdict(int) for _ in tables]
    views: dict[int, TableView] = {}  # table index → current view, only for tables with bands
    classes: dict[str, AreaClass] = {}
    raw_intervals = 0
    merged: list[list] = []  # [start, end, signature]

    points = sorted(events)
    for p, nxt in zip(points, points[1:]):
        touched = set()
        for delta, kind, item in events[p]:
            if kind == "row":
                i, band = item
                counts = bands_active[i]
                counts[band] += delta
                if counts[band] == 0:
                    del counts[band]
                touched.add(i)
            else:
                active = areas_active if kind == "area" else restricted_active
                active[item] += delta
                if active[item] == 0:
                    del active[item]
        for i in touched:
            if bands_active[i]:
                t = tables[i]
                views[i] = intern((t.service, t.origin, intern(tuple(sorted(bands_active[i])))))
            else:
                views.pop(i, None)

        if not areas_active:
            continue  # a gap: keys in no area are errors, not zones
        raw_intervals += 1
        (leaf,) = areas_active  # validated: areas never overlap
        rows = frozenset(v for v in views.values() if v[0] not in restricted_active)
        if include_area and leaf not in classes:
            classes[leaf] = area_class(ds, leaf)
        sig = intern((classes[leaf] if include_area else None, rows))
        start, end = p, nxt - 1
        if merged and merged[-1][1] == start - 1 and merged[-1][2] == sig:
            merged[-1][1] = end
        else:
            merged.append([start, end, sig])

    zone_ids: dict[Signature, int] = {}
    for _, _, sig in merged:
        zone_ids.setdefault(sig, len(zone_ids))
    signatures = list(zone_ids)

    return ZoneMap(
        starts=[s for s, _, _ in merged],
        ends=[e for _, e, _ in merged],
        zone_of_interval=[zone_ids[sig] for _, _, sig in merged],
        signatures=signatures,
        stats={
            "boundary_intervals": raw_intervals,
            "merged_intervals": len(merged),
            "zones": len(signatures),
        },
    )
