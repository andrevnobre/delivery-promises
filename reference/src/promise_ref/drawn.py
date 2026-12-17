"""Drawn delivery areas (Phase 7): polygons and the exact point test. Geo protocol, section 2.

Coordinates are integer millionths of a degree. Edges are straight lines in (longitude,
latitude); the ring closes from the last vertex back to the first. Inside includes the
boundary. Everything is integer arithmetic, so every implementation gets the same answer.
"""

from __future__ import annotations

from dataclasses import dataclass

LAT_MAX = 90_000_000
LNG_MAX = 180_000_000


class InvalidPolygon(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Point:
    lat: int
    lng: int


@dataclass(frozen=True, slots=True)
class Polygon:
    lat: tuple[int, ...]
    lng: tuple[int, ...]

    def __len__(self) -> int:
        return len(self.lat)

    def bbox(self) -> tuple[int, int, int, int]:
        """(lat_min, lat_max, lng_min, lng_max)."""
        return min(self.lat), max(self.lat), min(self.lng), max(self.lng)


def valid_point(p: Point) -> bool:
    return isinstance(p.lat, int) and isinstance(p.lng, int) and -LAT_MAX <= p.lat <= LAT_MAX and -LNG_MAX <= p.lng <= LNG_MAX


def _cross(ax: int, ay: int, bx: int, by: int, px: int, py: int) -> int:
    """> 0 if p is left of a→b, < 0 if right, 0 if on the line. x is longitude, y latitude."""
    return (bx - ax) * (py - ay) - (px - ax) * (by - ay)


def _on_segment(ax: int, ay: int, bx: int, by: int, px: int, py: int) -> bool:
    return (
        _cross(ax, ay, bx, by, px, py) == 0
        and min(ax, bx) <= px <= max(ax, bx)
        and min(ay, by) <= py <= max(ay, by)
    )


def contains(poly: Polygon, p: Point) -> bool:
    """Exact point-in-polygon, boundary inclusive (crossing number with integer orientation tests)."""
    xs, ys, x, y = poly.lng, poly.lat, p.lng, p.lat
    n = len(xs)
    inside = False
    for i in range(n):
        ax, ay, bx, by = xs[i], ys[i], xs[(i + 1) % n], ys[(i + 1) % n]
        if _on_segment(ax, ay, bx, by, x, y):
            return True
        if ay <= y < by and _cross(ax, ay, bx, by, x, y) > 0:  # upward edge, p strictly left
            inside = not inside
        elif by <= y < ay and _cross(ax, ay, bx, by, x, y) < 0:  # downward edge, p strictly right
            inside = not inside
    return inside


def _segments_touch(a: tuple[int, int], b: tuple[int, int], c: tuple[int, int], d: tuple[int, int]) -> bool:
    d1 = _cross(*c, *d, *a)
    d2 = _cross(*c, *d, *b)
    d3 = _cross(*a, *b, *c)
    d4 = _cross(*a, *b, *d)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return True
    return (
        _on_segment(*c, *d, *a)
        or _on_segment(*c, *d, *b)
        or _on_segment(*a, *b, *c)
        or _on_segment(*a, *b, *d)
    )


def validate(poly: Polygon) -> None:
    """A simple polygon: one ring of at least 3 vertices, coordinates in range, no repeated
    vertex, consecutive edges not folding back on each other, other edges never touching."""
    n = len(poly.lat)
    if n != len(poly.lng):
        raise InvalidPolygon("lat and lng lengths differ")
    if n < 3:
        raise InvalidPolygon("fewer than 3 vertices")
    pts = [(poly.lng[i], poly.lat[i]) for i in range(n)]
    if not all(valid_point(Point(y, x)) for x, y in pts):
        raise InvalidPolygon("coordinate out of range")
    if len(set(pts)) != n:
        raise InvalidPolygon("repeated vertex")
    for i in range(n):  # consecutive edges share one vertex; they must not overlap along a line
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
        if _cross(*a, *b, *c) == 0 and (_on_segment(*a, *b, *c) or _on_segment(*b, *c, *a)):
            raise InvalidPolygon(f"edges fold back at vertex {i}")
    if n == 3:
        if _cross(*pts[0], *pts[1], *pts[2]) == 0:
            raise InvalidPolygon("degenerate triangle")
        return
    boxes = [
        (min(pts[i][0], pts[(i + 1) % n][0]), max(pts[i][0], pts[(i + 1) % n][0]),
         min(pts[i][1], pts[(i + 1) % n][1]), max(pts[i][1], pts[(i + 1) % n][1]))
        for i in range(n)
    ]
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # adjacent through the closing edge
            bi, bj = boxes[i], boxes[j]
            if bi[1] < bj[0] or bj[1] < bi[0] or bi[3] < bj[2] or bj[3] < bi[2]:
                continue
            if _segments_touch(pts[i], pts[(i + 1) % n], pts[j], pts[(j + 1) % n]):
                raise InvalidPolygon(f"edges {i} and {j} touch")
