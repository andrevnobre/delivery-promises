"""The promise table (docs/promise-table.md): what the fast candidates precompute.

Three layers, split by what each depends on:

- **R, rates**: (service, origin, zone) → weight bands with price and transit days. From the
  zone signatures (zones.py): constant within a zone by construction, restricted services
  already left out.
- **D, dates**: (location, start day, service, transit days, destination area class) →
  delivery date. `now` only enters the date chain through the location's start day
  (domain section 6, step 1), and the destination only through its time zone and holidays.
- **E, entries**: (location, zone, weight class, start day) → per method, the best option's
  section 7 tuple (date, price, priority, location id, service id). E = R joined with D,
  for the band that holds the weight class.

A promise for a SKU at a key and `now`: zone of the key; the SKU's weight class; for each
location with stock, its start day at `now`, then E; the smallest tuple per method; tier =
date − today at the destination. That's the oracle's answer: tests check it.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

from .calendar import (
    MAX_TIER,
    is_carrier_working_day,
    is_location_business_day,
    move_forward,
    next_day_where,
)
from .dataset import Dataset
from .model import Location, Method, Service, Sku
from .oracle import MethodPromise, Promise
from .zones import ZoneMap, build_zones

INF = float("inf")


def start_day(loc: Location, now: datetime, ds: Dataset) -> date:
    """Domain section 6, step 1: the day the location starts handling an order placed at `now`.
    Changes only at the location's local midnight and cutoff: these instants bound the slots."""
    local = now.astimezone(ds.tree.time_zone(loc.area))
    today = local.date()

    def ok(d: date) -> bool:
        return is_location_business_day(d, loc, ds.holidays)

    return today if ok(today) and local.time() < loc.cutoff else next_day_where(today, ok)


def delivery_from_start(start: date, loc: Location, svc: Service, transit: int, destination: str, ds: Dataset) -> date:
    """Domain section 6, steps 2 to 5 (calendar.delivery_date without step 1)."""
    h = ds.holidays

    def location_ok(d: date) -> bool:
        return is_location_business_day(d, loc, h)

    def carrier_ok(d: date) -> bool:
        return is_carrier_working_day(d, svc, h)

    ready = move_forward(start, loc.handling_days, location_ok)
    dispatch = ready if carrier_ok(ready) else next_day_where(ready, carrier_ok)
    arrival = move_forward(dispatch, transit, carrier_ok)
    if not h.is_holiday_at(arrival, destination):
        return arrival
    return next_day_where(arrival, lambda d: carrier_ok(d) and not h.is_holiday_at(d, destination))


@dataclass
class PromiseTable:
    ds: Dataset
    zones: ZoneMap
    services: list[str]  # order of the weight class tuple
    edges: dict[str, list[int]]  # service → sorted band edges (every weight_min and weight_max)
    rates: dict[tuple[str, str, int], tuple]  # R: (service, origin, zone) → bands (wmin, wmax, price, transit)
    by_origin_zone: dict[tuple[str, int], list[str]]  # (origin, zone) → services with bands there
    zone_leaf: list[str]  # zone → a leaf area in it (same time zone and holidays as every other)
    _dates: dict = field(default_factory=dict)  # D, filled lazily
    _entries: dict = field(default_factory=dict)  # E, filled lazily

    @classmethod
    def build(cls, ds: Dataset) -> PromiseTable:
        zm = build_zones(ds, include_area=True)
        edges: dict[str, set[int]] = defaultdict(set)
        for (svc, _), t in ds.tables.items():
            for r in t.rows:
                edges[svc] |= {r.weight_min, r.weight_max}
        rates, by_oz = {}, defaultdict(list)
        for z, (_, views) in enumerate(zm.signatures):
            for svc, origin, bands in views:
                rates[(svc, origin, z)] = bands
                by_oz[(origin, z)].append(svc)
        leaf = [""] * len(zm.signatures)
        for s, z in zip(zm.starts, zm.zone_of_interval):
            if not leaf[z]:
                leaf[z] = ds.tree.leaf_for_key(s)
        return cls(ds, zm, sorted(ds.services), {k: sorted(v) for k, v in edges.items()}, rates, dict(by_oz), leaf)

    # -- weight classes -------------------------------------------------------------

    def weight_class(self, sku: Sku) -> tuple[int, ...]:
        """Per service, the position of the billable weight among the service's band edges:
        p means edges[p-1] < weight <= edges[p]. Every weight with the same tuple picks the
        same band in every table."""
        return tuple(
            bisect_left(self.edges.get(s, []), sku.billable_weight(self.ds.services[s])) for s in self.services
        )

    def _band(self, svc: str, p: int, bands: tuple):
        e = self.edges[svc]
        lo = e[p - 1] if p > 0 else -INF
        hi = e[p] if p < len(e) else INF
        for b in bands:
            if b[0] <= lo and hi <= b[1]:
                return b
        return None

    # -- layers ------------------------------------------------------------------------

    def date(self, loc_id: str, start: date, svc: str, transit: int, zone: int) -> date:
        """D, keyed by the destination's area class through the zone."""
        k = (loc_id, start, svc, transit, zone)
        if k not in self._dates:
            ds = self.ds
            self._dates[k] = delivery_from_start(start, ds.locations[loc_id], ds.services[svc], transit, self.zone_leaf[zone], ds)
        return self._dates[k]

    def entry(self, loc_id: str, zone: int, wclass: tuple[int, ...], start: date) -> dict[Method, tuple]:
        """E: best option per method from one location."""
        k = (loc_id, zone, wclass, start)
        if k in self._entries:
            return self._entries[k]
        loc = self.ds.locations[loc_id]
        best: dict[Method, tuple] = {}
        for svc in self.by_origin_zone.get((loc_id, zone), ()):
            b = self._band(svc, wclass[self.services.index(svc)], self.rates[(svc, loc_id, zone)])
            if b is None:
                continue
            when = self.date(loc_id, start, svc, b[3], zone)
            cand = (when, b[2], loc.priority, loc.id, svc)
            m = self.ds.services[svc].method
            if m not in best or cand < best[m]:
                best[m] = cand
        self._entries[k] = best
        return best

    # -- queries -----------------------------------------------------------------------

    def promise(self, sku_id: str, key: int, now: datetime) -> Promise:
        ds = self.ds
        zone = self.zones.zone_of(key)
        wclass = self.weight_class(ds.skus[sku_id])
        best: dict[Method, tuple] = {}
        for loc in ds.locations.values():
            if ds.available(sku_id, loc.id) < 1:
                continue
            for m, cand in self.entry(loc.id, zone, wclass, start_day(loc, now, ds)).items():
                if m not in best or cand < best[m]:
                    best[m] = cand
        today = now.astimezone(ds.tree.time_zone(self.zone_leaf[zone])).date()
        return Promise(
            {
                m: MethodPromise(when, min((when - today).days, MAX_TIER), price, loc_id, svc)
                for m, (when, price, _, loc_id, svc) in best.items()
            }
        )

    # -- sizes -------------------------------------------------------------------------

    def sizes(self, starts_per_location: int = 2) -> dict:
        """Counts of each layer for one simulated day (each location has two start days in it)."""
        classes = {self.weight_class(s) for s in self.ds.skus.values()}
        e_cells = 0
        for (origin, zone), svcs in self.by_origin_zone.items():
            for wc in classes:
                if any(self._band(s, wc[self.services.index(s)], self.rates[(s, origin, zone)]) for s in svcs):
                    e_cells += 1
        transits = defaultdict(set)
        for (svc, origin, zone), bands in self.rates.items():
            for b in bands:
                transits[(origin, svc, self.zone_class(zone))].add(b[3])
        return {
            "zones": len(self.zones.signatures),
            "intervals": len(self.zones.starts),
            "area_classes": len({self.zone_class(z) for z in range(len(self.zone_leaf))}),
            "weight_classes": len(classes),
            "R_cells": len(self.rates),
            "R_bands": sum(len(b) for b in self.rates.values()),
            "D_cells_per_day": starts_per_location * sum(len(v) for v in transits.values()),
            "E_cells": e_cells,
            "E_cells_per_day": starts_per_location * e_cells,
        }

    def zone_class(self, zone: int):
        return self.zones.signatures[zone][0]
