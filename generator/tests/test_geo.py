from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from promise_gen.catalog import SKUS, generate_catalog
from promise_gen.geo import DARK_ASSORTMENT, DARK_STORES, MICRO, generate_geo, buyer_points
from promise_gen.geography import generate_areas
from promise_gen.sources import load_municipalities
from promise_ref.drawn import Point, Polygon, contains, validate

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
START = datetime.fromisoformat("2027-03-08T10:00:00-03:00")


@pytest.fixture(scope="module")
def ms():
    return load_municipalities(RAW)


@pytest.fixture(scope="module")
def geo(ms):
    return generate_geo(ms, generate_catalog(SKUS["S"], 1, 7), "S", START, 7)


def _poly(p) -> Polygon:
    return Polygon(tuple(int(x) for x in p.lat), tuple(int(x) for x in p.lng))


def test_counts(geo):
    assert len(geo.stores) == DARK_STORES["S"]
    assert len(geo.areas) == len(geo.rows) == 2 * DARK_STORES["S"]
    assert len(geo.stock.sku) == DARK_STORES["S"] * DARK_ASSORTMENT["S"]
    assert len(geo.area_events) == 2 * DARK_STORES["S"]


def test_areas_are_simple_and_hold_their_store(geo):
    by_store = {s.id: s for s in geo.stores}
    for r in geo.rows:
        poly = _poly(geo.areas[r.area])
        validate(poly)
        s = by_store[r.origin]
        assert contains(poly, Point(s.lat, s.lng))


def test_inner_ring_is_cheaper(geo):
    for inner, outer in zip(geo.rows[::2], geo.rows[1::2]):
        assert inner.origin == outer.origin and inner.price < outer.price


def test_area_events_shrink_then_restore(geo):
    seen: dict[str, list] = {}
    for e in geo.area_events:
        validate(_poly(e.polygon))
        seen.setdefault(e.area, []).append(e)
    for a, (small, back) in seen.items():
        assert small.ts < back.ts
        assert (back.polygon.lat == geo.areas[a].lat).all() and (back.polygon.lng == geo.areas[a].lng).all()
        full = _poly(geo.areas[a])
        assert all(contains(full, Point(int(y), int(x))) for y, x in zip(small.polygon.lat, small.polygon.lng))
    ts = [e.ts for e in geo.area_events]
    assert ts == sorted(ts)


def test_points_agree_with_their_postal_code(ms):
    areas = generate_areas(ms, 7)
    ranges = {a.id: a.postal_ranges for a in areas}
    codes, lat, lng, muni = buyer_points(ms, areas, "S", 7)
    for c, m in list(zip(codes, muni))[:2000]:
        k = int(c)
        assert any(s <= k <= e for s, e in ranges[m])
    by_id = {m.ibge_code: m for m in ms}
    for y, x, m in list(zip(lat, lng, muni))[:2000]:
        t = by_id[m]
        assert abs(y / MICRO - t.lat) < 0.3 and abs(x / MICRO - t.lon) < 0.35  # within 30 km or so


def test_deterministic(ms, geo):
    again = generate_geo(ms, generate_catalog(SKUS["S"], 1, 7), "S", START, 7)
    assert [s.id for s in again.stores] == [s.id for s in geo.stores]
    assert all((again.areas[a].lat == geo.areas[a].lat).all() for a in geo.areas)
    assert (again.stock.sku == geo.stock.sku).all() and (again.stock_events_available == geo.stock_events_available).all()
