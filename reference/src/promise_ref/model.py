"""Entities from docs/domain.md, sections 3 to 5. Weekdays use Python's numbering: Monday = 0."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from enum import StrEnum

from .postal import PostalRange

MON_FRI = frozenset(range(5))
MON_SAT = frozenset(range(6))


class Method(StrEnum):
    SAME_DAY = "same_day"
    EXPRESS = "express"
    STANDARD = "standard"


@dataclass(frozen=True, slots=True)
class Location:
    id: str
    kind: str  # dc, store or seller; informational only
    area: str  # a leaf of the area tree
    working_weekdays: frozenset[int]
    cutoff: time
    handling_days: int
    priority: int = 0


@dataclass(frozen=True, slots=True)
class Service:
    id: str
    carrier: str
    method: Method
    working_weekdays: frozenset[int]
    cubic_divisor: int  # cm³ per kg
    currency: str  # ISO 4217; one per dataset
    restricted: tuple[PostalRange, ...] = ()


@dataclass(frozen=True, slots=True)
class RateRow:
    keys: PostalRange
    weight_min: int  # grams, exclusive
    weight_max: int  # grams, inclusive
    price: int  # minor currency units
    transit_days: int

    def covers(self, key: int, weight: int) -> bool:
        return key in self.keys and self.weight_min < weight <= self.weight_max

    def overlaps(self, other: RateRow) -> bool:
        return self.keys.overlaps(other.keys) and (
            self.weight_min < other.weight_max and other.weight_min < self.weight_max
        )


@dataclass(frozen=True, slots=True)
class RateTable:
    service: str
    origin: str  # location id
    rows: tuple[RateRow, ...]


@dataclass(frozen=True, slots=True)
class Sku:
    id: str
    weight: int  # grams
    length: int  # cm
    width: int
    height: int

    def billable_weight(self, service: Service) -> int:
        volume_g = self.length * self.width * self.height * 1000
        cubic = -(-volume_g // service.cubic_divisor)  # ceiling division
        return max(self.weight, cubic)


@dataclass(frozen=True, slots=True)
class DrawnRow:
    """A row of a drawn service's table (geo protocol, section 3): an area instead of a postal range."""

    area: str  # id of a drawn area (a polygon)
    weight_min: int  # grams, exclusive
    weight_max: int  # grams, inclusive
    price: int
    transit_days: int

    def rank(self) -> tuple[int, int, str]:
        """Order among overlapping rows that hold the point: fewest transit days, lowest price, lowest area id."""
        return (self.transit_days, self.price, self.area)


@dataclass(frozen=True, slots=True)
class DrawnTable:
    service: str
    origin: str
    rows: tuple[DrawnRow, ...]
