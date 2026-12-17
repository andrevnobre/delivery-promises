"""The oracle's promises for many SKUs at once: fast enough to check candidates on M and L.

`oracle._promise` loops over every location and service for every SKU and works out every
delivery date from scratch. For one listing query the destination and `now` are fixed, so
almost all of that is the same for every SKU. Here it's done once per query:

1. `KeyIndex.covering(key)`: the rate rows covering the destination key (by bisection).
2. `prepare`: for each (location, service) with such rows, each row's delivery date and
   the section 7 comparison tuple (date, price, priority, location id, service id).
3. `promise`: per SKU, only its stocked locations; per service, the one row whose weight
   band holds the billable weight; keep the smallest tuple per method.

Same rules, same tie-breaks, same tuples as the oracle, only reordered; `listing` then
hands the promises to `oracle.assemble`, the oracle's own filter, count, sort and slice.
Tests check it against the oracle on the golden dataset and on generated ones.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from .areas import AreaTree
from .calendar import Holidays, delivery_date, tier
from .drawn import Point, Polygon, contains
from .model import DrawnTable, Location, Method, RateRow, RateTable, Service, Sku
from .oracle import ListingResult, MethodPromise, Promise, assemble


class KeyIndex:
    """Rate rows by table, sorted by start key, to find the rows covering a key quickly."""

    def __init__(self, tables: Mapping[tuple[str, str], RateTable]):
        self.tables: dict[tuple[str, str], tuple[list[int], list[RateRow], int]] = {}
        for k, t in tables.items():
            self.put(k, t)

    def put(self, k: tuple[str, str], t: RateTable) -> None:
        rows = sorted(t.rows, key=lambda r: r.keys.start)
        longest = max((r.keys.end - r.keys.start for r in rows), default=0)
        self.tables[k] = ([r.keys.start for r in rows], rows, longest)

    def drop_service(self, service: str) -> None:
        for k in [k for k in self.tables if k[0] == service]:
            del self.tables[k]

    def covering(self, key: int) -> dict[tuple[str, str], RateTable]:
        out = {}
        for k, (starts, rows, longest) in self.tables.items():
            i = bisect_right(starts, key) - 1
            hit = []
            # A row covering `key` starts at most `longest` keys before it.
            while i >= 0 and starts[i] >= key - longest:
                if key <= rows[i].keys.end:
                    hit.append(rows[i])
                i -= 1
            if hit:
                out[k] = RateTable(k[0], k[1], tuple(hit))
        return out


@dataclass(frozen=True)
class Prepared:
    """Everything about one (destination key, `now`) that doesn't depend on the SKU."""

    # location id → [(service, [(weight_min, weight_max, comparison tuple)])]
    options: dict[str, list[tuple[Service, list[tuple[int, int, tuple]]]]]
    tiers: dict  # delivery date → tier
    now: datetime


def prepare(
    tables: Mapping[tuple[str, str], RateTable],
    locations: Mapping[str, Location],
    services: Mapping[str, Service],
    holidays: Holidays,
    tree: AreaTree,
    key: int,
    destination: str,
    now: datetime,
    point: Point | None = None,
    drawn_tables: Mapping[tuple[str, str], DrawnTable] | None = None,
    drawn_areas: Mapping[str, Polygon] | None = None,
) -> Prepared:
    """`tables` may hold more rows than those covering `key`; the others are skipped.

    Drawn tables (Phase 7) count only with a point. Their rows that hold it are listed in
    the order of geo protocol section 3 (transit, price, area id), so `promise` taking the
    first row whose band holds the weight picks the row the spec picks."""
    options: dict[str, list] = defaultdict(list)
    tiers = {}
    for (svc_id, loc_id), table in tables.items():
        svc, loc = services[svc_id], locations[loc_id]
        if any(key in r for r in svc.restricted):
            continue
        dates = {}
        entries = []
        for r in table.rows:
            if key not in r.keys:
                continue
            if r.transit_days not in dates:
                dates[r.transit_days] = delivery_date(now, loc, svc, r.transit_days, destination, holidays)
            when = dates[r.transit_days]
            if when not in tiers:
                tiers[when] = tier(now, when, destination, tree)
            entries.append((r.weight_min, r.weight_max, (when, r.price, loc.priority, loc.id, svc.id)))
        if entries:
            options[loc_id].append((svc, entries))
    if point is not None:
        for (svc_id, loc_id), dtable in (drawn_tables or {}).items():
            svc, loc = services[svc_id], locations[loc_id]
            held = sorted((r for r in dtable.rows if contains(drawn_areas[r.area], point)), key=lambda r: r.rank())
            entries = []
            for r in held:
                when = delivery_date(now, loc, svc, r.transit_days, destination, holidays)
                if when not in tiers:
                    tiers[when] = tier(now, when, destination, tree)
                entries.append((r.weight_min, r.weight_max, (when, r.price, loc.priority, loc.id, svc.id)))
            if entries:
                options[loc_id].append((svc, entries))
    return Prepared(dict(options), tiers, now)


def promise(prep: Prepared, sku: Sku, stock: Mapping[str, int]) -> Promise:
    best: dict[Method, tuple] = {}
    for loc_id, available in stock.items():
        if available < 1:
            continue
        for svc, entries in prep.options.get(loc_id, ()):
            weight = sku.billable_weight(svc)
            for wmin, wmax, candidate in entries:
                if wmin < weight <= wmax:  # postal rows never overlap; drawn rows come in spec order
                    if svc.method not in best or candidate < best[svc.method]:
                        best[svc.method] = candidate
                    break
    return Promise(
        {
            m: MethodPromise(when, prep.tiers[when], price, loc_id, svc_id)
            for m, (when, price, _, loc_id, svc_id) in best.items()
        }
    )


def listing(
    prep: Prepared,
    skus: Sequence[Sku],
    stock_of: Callable[[str], Mapping[str, int]],
    *,
    max_tier: int | None = None,
    methods: Iterable[Method] | None = None,
    sort: str = "relevance",
    offset: int = 0,
    limit: int = 48,
) -> ListingResult:
    """Section 8 for SKUs in candidate order (no duplicate check: categories have none)."""
    if sort not in ("relevance", "fastest"):
        raise ValueError(f"unknown sort {sort}")
    wanted = None if methods is None else list(dict.fromkeys(methods))
    promises = [(s.id, promise(prep, s, stock_of(s.id))) for s in skus]
    return assemble(promises, max_tier=max_tier, methods=wanted, sort=sort, offset=offset, limit=limit)
