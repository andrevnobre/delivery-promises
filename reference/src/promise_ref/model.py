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


@dataclass(frozen=True)
class Location:
    id: str
    kind: str  # dc, store or seller; informational only
    area: str  # a leaf of the area tree
    working_weekdays: frozenset[int]
    cutoff: time
    handling_days: int
    priority: int = 0


@dataclass(frozen=True)
class Service:
    id: str
    carrier: str
    method: Method
    working_weekdays: frozenset[int]
    cubic_divisor: int  # cm³ per kg
    restricted: tuple[PostalRange, ...] = ()
