"""The oracle: promises and listing queries straight from raw tables (docs/domain.md, sections 6 to 8).

No zones, no precomputation, no indexes. Every loop is the loop the spec describes.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from .calendar import MAX_TIER, delivery_date, tier
from .country import resolve
from .dataset import Dataset
from .drawn import Point, contains, valid_point
from .model import Method


class UnknownSku(LookupError):
    pass


class DuplicateSku(ValueError):
    pass


class InvalidPoint(ValueError):
    """A query's point that isn't two integers within ±90° / ±180° (geo protocol, section 3)."""


def check_point(point: Point | None) -> None:
    if point is not None and not valid_point(point):
        raise InvalidPoint(f"invalid point {point}")


@dataclass(frozen=True)
class MethodPromise:
    date: date
    tier: int
    price: int
    location: str
    service: str


@dataclass(frozen=True)
class Promise:
    methods: dict[Method, MethodPromise]

    def best_tier(self, methods: Iterable[Method] | None = None) -> int | None:
        """Smallest tier across `methods` (all methods when None); None if undeliverable."""
        wanted = self.methods if methods is None else [m for m in methods if m in self.methods]
        tiers = [self.methods[m].tier for m in wanted]
        return min(tiers) if tiers else None


def promise(ds: Dataset, sku_id: str, postal_code: str, now: datetime, point: Point | None = None) -> Promise:
    key, destination = resolve(ds.adapter, ds.tree, postal_code)
    check_point(point)
    return _promise(ds, sku_id, key, destination, now, point)


def _promise(ds: Dataset, sku_id: str, key: int, destination: str, now: datetime, point: Point | None = None) -> Promise:
    sku = ds.skus.get(sku_id)
    if sku is None:
        raise UnknownSku(sku_id)

    best: dict[Method, tuple] = {}
    for loc in ds.locations.values():
        if ds.available(sku.id, loc.id) < 1:
            continue
        for svc in ds.services.values():
            table = ds.tables.get((svc.id, loc.id))
            if table is None:
                continue
            if any(key in r for r in svc.restricted):
                continue
            weight = sku.billable_weight(svc)
            rows = [r for r in table.rows if r.covers(key, weight)]
            if not rows:
                continue
            (row,) = rows  # validated: rows never overlap
            when = delivery_date(now, loc, svc, row.transit_days, destination, ds.holidays)
            # Section 7 tie-break order, as a tuple compared left to right.
            candidate = (when, row.price, loc.priority, loc.id, svc.id)
            if svc.method not in best or candidate < best[svc.method]:
                best[svc.method] = candidate
        if point is None:
            continue  # without a point, drawn services offer nothing
        for (svc_id, origin), dtable in ds.drawn_tables.items():
            if origin != loc.id:
                continue
            svc = ds.services[svc_id]
            weight = sku.billable_weight(svc)
            held = [r for r in dtable.rows if r.weight_min < weight <= r.weight_max and contains(ds.drawn_areas[r.area], point)]
            if not held:
                continue
            row = min(held, key=lambda r: r.rank())  # overlapping rows: geo protocol, section 3
            when = delivery_date(now, loc, svc, row.transit_days, destination, ds.holidays)
            candidate = (when, row.price, loc.priority, loc.id, svc.id)
            if svc.method not in best or candidate < best[svc.method]:
                best[svc.method] = candidate

    return Promise(
        {
            method: MethodPromise(when, tier(now, when, destination, ds.tree), price, loc_id, svc_id)
            for method, (when, price, _, loc_id, svc_id) in best.items()
        }
    )


@dataclass(frozen=True)
class ListingItem:
    sku: str
    best_tier: int | None
    methods: dict[Method, MethodPromise]


@dataclass(frozen=True)
class ListingResult:
    page: list[ListingItem]
    total: int
    tier_counts: list[int] = field(default_factory=lambda: [0] * (MAX_TIER + 1))


def listing(
    ds: Dataset,
    skus: Sequence[str],
    postal_code: str,
    now: datetime,
    *,
    max_tier: int | None = None,
    methods: Iterable[Method] | None = None,
    sort: str = "relevance",
    offset: int = 0,
    limit: int = 48,
    point: Point | None = None,
) -> ListingResult:
    """Section 8, by brute force: compute every promise, then filter, count, sort and slice."""
    if len(set(skus)) != len(skus):
        raise DuplicateSku("duplicate SKUs in the candidate list")
    if sort not in ("relevance", "fastest"):
        raise ValueError(f"unknown sort {sort}")
    wanted = None if methods is None else list(dict.fromkeys(methods))
    key, destination = resolve(ds.adapter, ds.tree, postal_code)
    check_point(point)

    promises = [(sku_id, _promise(ds, sku_id, key, destination, now, point)) for sku_id in skus]
    return assemble(promises, max_tier=max_tier, methods=wanted, sort=sort, offset=offset, limit=limit)


def assemble(
    promises: Sequence[tuple[str, Promise]],
    *,
    max_tier: int | None = None,
    methods: Sequence[Method] | None = None,
    sort: str = "relevance",
    offset: int = 0,
    limit: int = 48,
) -> ListingResult:
    """Section 8 from the promises of the candidate SKUs, in candidate order: filter, count, sort, slice."""
    wanted = methods
    items = []
    for sku_id, p in promises:
        shown = {m: mp for m, mp in p.methods.items() if wanted is None or m in wanted}
        items.append(ListingItem(sku_id, p.best_tier(wanted), shown))

    counts = [0] * (MAX_TIER + 1)
    for it in items:
        if it.best_tier is not None:
            counts[it.best_tier] += 1

    if max_tier is not None or wanted is not None:
        items = [it for it in items if it.best_tier is not None]
    if max_tier is not None:
        items = [it for it in items if it.best_tier <= max_tier]
    if sort == "fastest":
        # Stable sort keeps relevance order within a tier; undeliverable last.
        items.sort(key=lambda it: MAX_TIER + 1 if it.best_tier is None else it.best_tier)

    return ListingResult(items[offset : offset + limit], len(items), counts)
