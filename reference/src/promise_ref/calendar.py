"""Business days and the delivery date chain (docs/domain.md, sections 2, 6 and 7).

Written to mirror the spec step by step, not to be fast.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta

from .areas import AreaTree
from .model import Location, Service

MAX_TIER = 10
# A safety net: no real calendar has a year without a qualifying day.
_SEARCH_LIMIT_DAYS = 366


class Holidays:
    def __init__(self, tree: AreaTree, holidays: Iterable[tuple[date, str]] = ()) -> None:
        self.tree = tree
        self._by_area: dict[str, set[date]] = {}
        for day, area in holidays:
            if area not in tree.areas:
                raise ValueError(f"holiday on unknown area {area}")
            self._by_area.setdefault(area, set()).add(day)

    def is_holiday_at(self, day: date, leaf: str) -> bool:
        """Attached to the leaf or to any of its ancestors."""
        return any(day in self._by_area.get(a, ()) for a in self.tree.ancestors_and_self(leaf))

    def dates_at(self, leaf: str) -> frozenset[date]:
        """Every holiday at the leaf: its own and its ancestors'."""
        days: set[date] = set()
        for a in self.tree.ancestors_and_self(leaf):
            days |= self._by_area.get(a, set())
        return frozenset(days)

    def is_national(self, day: date) -> bool:
        return day in self._by_area.get(self.tree.root.id, ())


def is_location_business_day(day: date, location: Location, holidays: Holidays) -> bool:
    return day.weekday() in location.working_weekdays and not holidays.is_holiday_at(day, location.area)


def is_carrier_working_day(day: date, service: Service, holidays: Holidays) -> bool:
    return day.weekday() in service.working_weekdays and not holidays.is_national(day)


def next_day_where(day: date, ok: Callable[[date], bool]) -> date:
    """The first day strictly after `day` for which ok() holds."""
    for _ in range(_SEARCH_LIMIT_DAYS):
        day += timedelta(days=1)
        if ok(day):
            return day
    raise ValueError("no qualifying day within a year; check the calendars")


def move_forward(day: date, n: int, ok: Callable[[date], bool]) -> date:
    """Take the next qualifying day, n times. n = 0 leaves the day unchanged."""
    for _ in range(n):
        day = next_day_where(day, ok)
    return day


def delivery_date(
    now: datetime,
    location: Location,
    service: Service,
    transit_days: int,
    destination: str,
    holidays: Holidays,
) -> date:
    """The five steps of docs/domain.md, section 6."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    def location_ok(d: date) -> bool:
        return is_location_business_day(d, location, holidays)

    def carrier_ok(d: date) -> bool:
        return is_carrier_working_day(d, service, holidays)

    # 1. Start day, in the location's time zone.
    local = now.astimezone(holidays.tree.time_zone(location.area))
    today = local.date()
    if location_ok(today) and local.time() < location.cutoff:
        start = today
    else:
        start = next_day_where(today, location_ok)

    # 2. Ready day.
    ready = move_forward(start, location.handling_days, location_ok)

    # 3. Dispatch day.
    dispatch = ready if carrier_ok(ready) else next_day_where(ready, carrier_ok)

    # 4. Arrival day.
    arrival = move_forward(dispatch, transit_days, carrier_ok)

    # 5. Delivery date: holidays at the destination only affect the last day.
    if not holidays.is_holiday_at(arrival, destination):
        return arrival
    return next_day_where(arrival, lambda d: carrier_ok(d) and not holidays.is_holiday_at(d, destination))


def tier(now: datetime, delivery: date, destination: str, tree: AreaTree) -> int:
    """Calendar days from today at the destination to the delivery date, capped at 10."""
    today = now.astimezone(tree.time_zone(destination)).date()
    days = (delivery - today).days
    if days < 0:
        raise ValueError("delivery date before today")
    return min(days, MAX_TIER)
