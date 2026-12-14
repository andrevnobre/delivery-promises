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

# What a key "sees" in one rate table: (service, origin, weight_min, weight_max, price, transit_days).
RowView = tuple[str, str, int, int, int, int]
AreaClass = tuple[str, frozenset[date]]  # (time zone, holidays at the leaf)
Signature = tuple[AreaClass | None, frozenset[RowView]]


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
    rows = frozenset(
        (t.service, t.origin, r.weight_min, r.weight_max, r.price, r.transit_days)
        for t in ds.tables.values()
        if t.service not in restricted
        for r in t.rows
        if key in r.keys
    )
    return (area_class(ds, leaf) if include_area else None, rows)


def build_zones(ds: Dataset, include_area: bool = True) -> ZoneMap:
    """Sweep over every range boundary, keeping the set of things active at each point."""
    # Every range contributes "add at start" and "remove at end + 1".
    events: dict[int, list[tuple[int, object]]] = defaultdict(list)

    def add(start: int, end: int, item: object) -> None:
        events[start].append((+1, item))
        events[end + 1].append((-1, item))

    for area in ds.tree.areas.values():
        for r in area.postal_ranges:
            add(r.start, r.end, ("area", area.id))
    for svc in ds.services.values():
        for r in svc.restricted:
            add(r.start, r.end, ("restricted", svc.id))
    for t in ds.tables.values():
        for r in t.rows:
            add(r.keys.start, r.keys.end, ("row", (t.service, t.origin, r.weight_min, r.weight_max, r.price, r.transit_days)))

    points = sorted(events)
    active: dict[object, int] = defaultdict(int)
    classes: dict[str, AreaClass] = {}
    raw_intervals = 0

    # (start, end, signature) after merging neighbours with the same signature.
    merged: list[list] = []
    for p, nxt in zip(points, points[1:]):
        for delta, item in events[p]:
            active[item] += delta
            if active[item] == 0:
                del active[item]
        leaves = [x for kind, x in active if kind == "area"]
        if not leaves:
            continue  # a gap: keys in no area are errors, not zones
        raw_intervals += 1
        (leaf,) = leaves  # validated: areas never overlap
        restricted = {x for kind, x in active if kind == "restricted"}
        rows = frozenset(x for kind, x in active if kind == "row" and x[0] not in restricted)
        if include_area and leaf not in classes:
            classes[leaf] = area_class(ds, leaf)
        sig = (classes[leaf] if include_area else None, rows)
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
