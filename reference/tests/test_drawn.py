import random

import pytest

from promise_ref.drawn import InvalidPolygon, Point, Polygon, contains, validate

SQUARE = Polygon(lat=(0, 0, 10, 10), lng=(0, 10, 10, 0))  # lat, lng; edges along both axes
# A "C" shape: concave, so a ray from inside the notch crosses edges twice.
C_SHAPE = Polygon(lat=(0, 0, 3, 3, 7, 7, 10, 10), lng=(0, 10, 10, 3, 3, 10, 10, 0))


@pytest.mark.parametrize(
    "lat,lng,want",
    [
        (5, 5, True),
        (0, 0, True),  # vertex
        (0, 5, True),  # bottom edge
        (10, 5, True),  # top edge
        (5, 10, True),  # right edge
        (5, 0, True),  # left edge
        (5, 11, False),
        (11, 5, False),
        (-1, -1, False),
        (10, 11, False),  # on the top edge's line, past its end
    ],
)
def test_square(lat, lng, want):
    validate(SQUARE)
    assert contains(SQUARE, Point(lat, lng)) is want


@pytest.mark.parametrize(
    "lat,lng,want",
    [
        (1, 5, True),
        (5, 2, True),
        (5, 5, False),  # in the notch
        (5, 3, True),  # on the notch's back edge
        (3, 7, True),  # on the notch's lower edge
        (7, 10, True),  # vertex
        (5, 10, False),  # on the line of the outer right edge, but in the notch's mouth
        (3, 10, True),  # vertex at the mouth
    ],
)
def test_c_shape(lat, lng, want):
    validate(C_SHAPE)
    assert contains(C_SHAPE, Point(lat, lng)) is want


def _brute(poly: Polygon, p: Point) -> bool:
    """Winding number with exact rationals, independent of the crossing-number code."""
    from fractions import Fraction

    n = len(poly)
    for i in range(n):  # boundary
        ay, ax, by, bx = poly.lat[i], poly.lng[i], poly.lat[(i + 1) % n], poly.lng[(i + 1) % n]
        if (bx - ax) * (p.lat - ay) == (p.lng - ax) * (by - ay) and min(ax, bx) <= p.lng <= max(ax, bx) and min(ay, by) <= p.lat <= max(ay, by):
            return True
    hits = 0
    for i in range(n):  # rightward ray, counting crossings at exact rational x
        ay, ax, by, bx = poly.lat[i], poly.lng[i], poly.lat[(i + 1) % n], poly.lng[(i + 1) % n]
        if (ay > p.lat) != (by > p.lat):
            x = ax + Fraction(p.lat - ay) * (bx - ax) / (by - ay)
            if x > p.lng:
                hits += 1
    return hits % 2 == 1


def test_random_star_polygons_against_brute_force():
    import math

    rng = random.Random(5)
    for _ in range(200):
        n = rng.randint(3, 30)
        angles = sorted(rng.uniform(0, 2 * math.pi) for _ in range(n))
        lat = tuple(round(100 * rng.uniform(0.3, 1) * math.sin(a)) for a in angles)
        lng = tuple(round(100 * rng.uniform(0.3, 1) * math.cos(a)) for a in angles)
        poly = Polygon(lat, lng)
        try:
            validate(poly)
        except InvalidPolygon:
            continue
        for _ in range(50):
            p = Point(rng.randint(-110, 110), rng.randint(-110, 110))
            assert contains(poly, p) == _brute(poly, p)
        for i in range(n):  # every vertex is inside
            assert contains(poly, Point(lat[i], lng[i]))


@pytest.mark.parametrize(
    "poly",
    [
        Polygon((0, 0), (0, 1)),  # too few
        Polygon((0, 0, 0), (0, 1, 2)),  # degenerate
        Polygon((0, 0, 10, 10), (0, 10, 0, 10)),  # bow tie
        Polygon((0, 0, 10, 0), (0, 10, 10, 0)),  # repeated vertex
        Polygon((0, 0, 0, 10), (0, 10, 5, 0)),  # folds back along the bottom edge
        Polygon((0, 0, 5, 10, 10, 5), (0, 10, 10, 10, 0, 10)),  # touches itself at a point
        Polygon((0, 0, 91_000_000), (0, 10, 0)),  # latitude out of range
    ],
)
def test_invalid(poly):
    with pytest.raises(InvalidPolygon):
        validate(poly)
