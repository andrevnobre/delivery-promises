"""#45: drawn delivery areas (Phase 7). Geo protocol, section 4. All synthetic.

Added to an existing dataset as separate geo_* files, so earlier phases read the same bytes.

- Dark stores: new `store` locations with a point, in municipalities of 500k+ people,
  drawn by population (a big city gets several). Open every day, cutoff 22:00, handling 0,
  priority 0. The point is uniform in a disk of 0.6 × the city's urban radius.
- Urban radius of a municipality: sqrt(population / (π × 3,000 people per km²)), clipped to
  2..30 km. Buyers live inside it, stores in its centre.
- One drawn service, `quick` (same day, transit 0, every day). Each store draws two rings:
  inner (radius 1.5–3 km) and outer (3–8 km, at least 1 km wider than the inner, dearer).
  A circle is a regular 64-gon. For 30% of stores the outer ring is a hand-drawn-like
  polygon instead: 12–40 vertices at sorted random angles and 60–120% of the radius, which
  is star-shaped around the store and so simple.
- Coordinates are integer millionths of a degree (geo protocol, section 2).
- Stock: each dark store carries a popularity-weighted sample of first-party SKUs among the
  10 × assortment most popular, 1–30 units. Stock events over the same hour as the main
  stream, by popularity, with the same rules.
- Area events: every store shrinks its outer ring once in the hour (vertices pulled towards
  the store to 50–80%) and restores it 5–20 minutes later. Each event carries the area's
  new vertices.
- Buyer points: a pool per dataset. Municipality by population, postal key uniform in its
  ranges, point uniform in its urban disk, so point and code agree.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from promise_ref.model import Method

from .catalog import EVENT_WINDOW, Catalog, Stock, _rng, generate_events
from .geography import GeneratedArea
from .sources import Municipality

DARK_STORES = {"S": 20, "M": 200, "L": 1_000}
DARK_ASSORTMENT = {"S": 500, "M": 3_000, "L": 10_000}
GEO_EVENTS = {"S": 2_000, "M": 20_000, "L": 100_000}
BUYER_POINTS = {"S": 20_000, "M": 100_000, "L": 100_000}
BIG_CITY = 500_000
DENSITY = 3_000  # people per km² of urban area
URBAN_KM = (2.0, 30.0)
STORE_SPREAD = 0.6
CIRCLE_VERTICES = 64
HAND_DRAWN = 0.3
INNER_KM = (1.5, 3.0)
OUTER_KM = (3.0, 8.0)
MIN_GAP_KM = 1.0
WEIGHT_MAX = 10_000  # grams
SERVICE = "quick"
WEEKDAYS = frozenset(range(7))
CUTOFF = "22:00"
KM_PER_DEGREE = 6371.0088 * math.pi / 180
MICRO = 1_000_000


@dataclass
class Polygon:
    lat: np.ndarray  # int64 millionths of a degree
    lng: np.ndarray


@dataclass
class DarkStore:
    id: str
    area: str  # municipality IBGE code
    lat: int
    lng: int


@dataclass
class GeoRow:
    origin: str
    area: str
    price: int


@dataclass
class AreaEvent:
    ts: np.datetime64
    area: str
    polygon: Polygon


@dataclass
class Geo:
    stores: list[DarkStore]
    areas: dict[str, Polygon]  # area id -> polygon, in id order
    rows: list[GeoRow]
    stock: Stock  # location index into `stores`
    stock_events_ts: np.ndarray
    stock_events_row: np.ndarray
    stock_events_available: np.ndarray
    area_events: list[AreaEvent]


def urban_km(m: Municipality) -> float:
    r = math.sqrt((m.population or 0) / (math.pi * DENSITY))
    return min(max(r, URBAN_KM[0]), URBAN_KM[1])


def _offset(lat: float, lng: float, km: np.ndarray, angle: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Points at `km` from (lat, lng) in direction `angle` (radians from east), in degrees.
    Local flat approximation: fine at these distances, and the result is the polygon anyway."""
    dlat = km * np.sin(angle) / KM_PER_DEGREE
    dlng = km * np.cos(angle) / (KM_PER_DEGREE * math.cos(math.radians(lat)))
    return lat + dlat, lng + dlng


def _micro(x: np.ndarray) -> np.ndarray:
    return np.rint(np.asarray(x) * MICRO).astype(np.int64)


def _disk(lat: float, lng: float, km: float, n: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    r = km * np.sqrt(rng.random(n))
    return _offset(lat, lng, r, rng.uniform(0, 2 * math.pi, n))


def circle(lat: float, lng: float, km: float) -> Polygon:
    angle = 2 * math.pi * np.arange(CIRCLE_VERTICES) / CIRCLE_VERTICES
    la, ln = _offset(lat, lng, np.full(CIRCLE_VERTICES, km), angle)
    return Polygon(_micro(la), _micro(ln))


def hand_drawn(lat: float, lng: float, km: float, rng: np.random.Generator) -> Polygon:
    n = int(rng.integers(12, 41))
    while True:  # keep vertices apart, so rounding never makes two of them meet
        angle = np.sort(rng.uniform(0, 2 * math.pi, n))
        if np.diff(np.append(angle, angle[0] + 2 * math.pi)).min() > 0.02:
            break
    la, ln = _offset(lat, lng, km * rng.uniform(0.6, 1.2, n), angle)
    return Polygon(_micro(la), _micro(ln))


def shrink(p: Polygon, lat: int, lng: int, factor: float) -> Polygon:
    return Polygon(np.rint(lat + (p.lat - lat) * factor).astype(np.int64), np.rint(lng + (p.lng - lng) * factor).astype(np.int64))


def place_stores(ms: list[Municipality], scale: str, seed: int) -> list[DarkStore]:
    rng = _rng(seed, "geo-stores")
    big = sorted((m for m in ms if (m.population or 0) >= BIG_CITY), key=lambda m: m.ibge_code)
    w = np.array([m.population for m in big], dtype=float)
    towns = rng.choice(len(big), size=DARK_STORES[scale], p=w / w.sum())
    stores = []
    for i, t in enumerate(towns):
        m = big[t]
        la, ln = _disk(m.lat, m.lon, STORE_SPREAD * urban_km(m), 1, rng)
        stores.append(DarkStore(f"dark-{i:04d}", m.ibge_code, int(_micro(la)[0]), int(_micro(ln)[0])))
    return stores


def draw_areas(stores: list[DarkStore], seed: int) -> tuple[dict[str, Polygon], list[GeoRow]]:
    rng = _rng(seed, "geo-areas")
    areas: dict[str, Polygon] = {}
    rows: list[GeoRow] = []
    for s in stores:
        lat, lng = s.lat / MICRO, s.lng / MICRO
        inner = rng.uniform(*INNER_KM)
        outer = max(rng.uniform(*OUTER_KM), inner + MIN_GAP_KM)
        drawn = rng.random() < HAND_DRAWN
        base = int(rng.integers(5, 10)) * 100 - 10  # 490 .. 890 cents
        extra = int(rng.integers(3, 8)) * 100  # outer ring costs 3 .. 7 more
        a_in, a_out = f"ga-{len(areas):06d}", f"ga-{len(areas) + 1:06d}"
        areas[a_in] = circle(lat, lng, inner)
        areas[a_out] = hand_drawn(lat, lng, outer, rng) if drawn else circle(lat, lng, outer)
        rows += [GeoRow(s.id, a_in, base), GeoRow(s.id, a_out, base + extra)]
    return areas, rows


def dark_stock(cat: Catalog, n_stores: int, scale: str, seed: int) -> Stock:
    rng = _rng(seed, "geo-stock")
    fp = np.flatnonzero(cat.owner < 0)
    assortment = min(DARK_ASSORTMENT[scale], len(fp))
    pool = fp[np.argsort(-cat.popularity[fp], kind="stable")[: 10 * assortment]]
    w = cat.popularity[pool] / cat.popularity[pool].sum()
    skus, locs, qty = [], [], []
    for s in range(n_stores):
        keys = np.log(rng.random(len(pool))) / w
        skus.append(np.sort(pool[np.argpartition(-keys, assortment - 1)[:assortment]]))
        locs.append(np.full(assortment, s))
        qty.append(rng.integers(1, 31, assortment))
    sku, loc, q = np.concatenate(skus), np.concatenate(locs), np.concatenate(qty)
    order = np.lexsort((loc, sku))
    return Stock(sku[order], loc[order], q[order])


def area_events(stores: list[DarkStore], areas: dict[str, Polygon], rows: list[GeoRow], start: datetime, seed: int) -> list[AreaEvent]:
    rng = _rng(seed, "geo-area-events")
    t0 = np.datetime64(start.replace(tzinfo=None) - (start.utcoffset() or timedelta()), "ms")
    window = int(EVENT_WINDOW.total_seconds() * 1000)
    outer = {r.origin: r.area for r in rows[1::2]}
    events = []
    for s in stores:
        a = outer[s.id]
        at = int(rng.integers(0, window - 20 * 60_000))
        back = at + int(rng.integers(5 * 60_000, 20 * 60_000 + 1))
        small = shrink(areas[a], s.lat, s.lng, float(rng.uniform(0.5, 0.8)))
        events.append(AreaEvent(t0 + np.timedelta64(at, "ms"), a, small))
        events.append(AreaEvent(t0 + np.timedelta64(back, "ms"), a, areas[a]))
    events.sort(key=lambda e: (e.ts, e.area))
    return events


def buyer_points(
    ms: list[Municipality], areas: list[GeneratedArea], scale: str, seed: int
) -> tuple[list[str], np.ndarray, np.ndarray, list[str]]:
    """(postal codes, lat, lng, municipality) for the pool. Only municipalities with postal ranges."""
    rng = _rng(seed, "geo-points")
    ranges = {a.id: a.postal_ranges for a in areas if a.postal_ranges}
    towns = sorted((m for m in ms if m.ibge_code in ranges and m.population), key=lambda m: m.ibge_code)
    w = np.array([m.population for m in towns], dtype=float)
    picks = rng.choice(len(towns), size=BUYER_POINTS[scale], p=w / w.sum())
    codes, lat, lng, muni = [], np.empty(len(picks)), np.empty(len(picks)), []
    for i, t in enumerate(picks):
        m = towns[t]
        rs = ranges[m.ibge_code]
        sizes = np.array([e - s + 1 for s, e in rs], dtype=float)
        s, e = rs[int(rng.choice(len(rs), p=sizes / sizes.sum()))]
        codes.append(f"{int(rng.integers(s, e + 1)):08d}")
        la, ln = _disk(m.lat, m.lon, urban_km(m), 1, rng)
        lat[i], lng[i] = la[0], ln[0]
        muni.append(m.ibge_code)
    return codes, _micro(lat), _micro(lng), muni


def generate_geo(
    ms: list[Municipality], cat: Catalog, scale: str, start: datetime, seed: int
) -> Geo:
    stores = place_stores(ms, scale, seed)
    areas, rows = draw_areas(stores, seed)
    stock = dark_stock(cat, len(stores), scale, seed)
    ev = generate_events(cat, stock, GEO_EVENTS[scale], start, seed, part="geo-events")
    return Geo(stores, areas, rows, stock, ev.ts, ev.row, ev.available, area_events(stores, areas, rows, start, seed))


METHOD = Method.SAME_DAY
