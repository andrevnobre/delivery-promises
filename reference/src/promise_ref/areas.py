"""Administrative area tree (docs/domain.md, section 1).

The root is the country. Time zones are inherited from the nearest ancestor
that sets one. Postal ranges sit on leaves only, and every postal key belongs
to at most one leaf.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from .postal import PostalRange


class InvalidAreaTree(ValueError):
    pass


@dataclass(frozen=True)
class Area:
    id: str
    parent: str | None
    time_zone: str | None = None
    postal_ranges: tuple[PostalRange, ...] = ()


@dataclass
class AreaTree:
    areas: dict[str, Area] = field(default_factory=dict)
    # Built by validate(): (start, end, leaf id) sorted by start, for lookup.
    _index: list[tuple[int, int, str]] = field(default_factory=list, repr=False)
    _starts: list[int] = field(default_factory=list, repr=False)

    def add(self, area: Area) -> None:
        if area.id in self.areas:
            raise InvalidAreaTree(f"duplicate area {area.id}")
        self.areas[area.id] = area

    @property
    def root(self) -> Area:
        roots = [a for a in self.areas.values() if a.parent is None]
        if len(roots) != 1:
            raise InvalidAreaTree(f"expected one root, found {len(roots)}")
        return roots[0]

    def ancestors_and_self(self, area_id: str) -> list[str]:
        """[area_id, parent, ..., root]."""
        chain = []
        current: str | None = area_id
        while current is not None:
            if current in chain:
                raise InvalidAreaTree(f"cycle at {current}")
            chain.append(current)
            current = self.areas[current].parent
        return chain

    def is_leaf(self, area_id: str) -> bool:
        return not any(a.parent == area_id for a in self.areas.values())

    def time_zone(self, area_id: str) -> ZoneInfo:
        for a in self.ancestors_and_self(area_id):
            tz = self.areas[a].time_zone
            if tz is not None:
                return ZoneInfo(tz)
        raise InvalidAreaTree(f"no time zone for {area_id}")

    def validate(self) -> None:
        root = self.root
        children: dict[str, int] = {}
        for a in self.areas.values():
            if a.parent is not None:
                if a.parent not in self.areas:
                    raise InvalidAreaTree(f"{a.id}: unknown parent {a.parent}")
                children[a.parent] = children.get(a.parent, 0) + 1
        for a in self.areas.values():
            chain = self.ancestors_and_self(a.id)  # raises on cycles
            if chain[-1] != root.id:
                raise InvalidAreaTree(f"{a.id} is not under the root")
            is_leaf = a.id not in children
            if a.postal_ranges and not is_leaf:
                raise InvalidAreaTree(f"{a.id}: postal ranges on a non-leaf")
            if is_leaf:
                self.time_zone(a.id)  # raises if none is inherited

        index = sorted(
            (r.start, r.end, a.id) for a in self.areas.values() for r in a.postal_ranges
        )
        for (s1, e1, a1), (s2, e2, a2) in zip(index, index[1:]):
            if s2 <= e1:
                raise InvalidAreaTree(f"postal ranges overlap: {a1} [{s1},{e1}] and {a2} [{s2},{e2}]")
        self._index = index
        self._starts = [s for s, _, _ in index]

    def leaf_for_key(self, key: int) -> str | None:
        """The leaf whose postal ranges contain `key`, or None if no leaf does."""
        i = bisect.bisect_right(self._starts, key) - 1
        if i >= 0:
            start, end, leaf = self._index[i]
            if start <= key <= end:
                return leaf
        return None
