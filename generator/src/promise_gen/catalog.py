"""#11: catalog, stock and a stream of stock events. Vectorized with numpy, so scale L (10M SKUs) fits.

Catalog
- Products with 1 to 10 variants (sizes, colours); variants share weight and dimensions.
- Weight: log-normal, median 600 g, clipped to 20 g .. 80 kg. Volume from weight and a
  log-normal density, so most parcels are small and dense, some light and bulky.
- Popularity: Zipf-like (1 / rank^0.9) over a random order of SKUs.
- Ownership: 80% first-party (stocked by DCs and stores), 20% marketplace, each
  product owned by one seller (sellers drawn Zipf-like too).

Stock
- First-party SKU: in k DCs, k = 1 + Binomial(DCs - 1, q), q = 0.02 + 0.3 × popularity percentile³:
  the long tail sits in one or two DCs, the most popular SKUs in many.
- Stores: each carries a popularity-weighted sample of first-party SKUs, low quantities.
- Marketplace SKU: only at its seller.
- 5% of SKUs have no stock anywhere; 1% of stock rows are explicit zeros.

Events
- Changes to existing stock rows, popular SKUs more often: sell-outs (to 0), sales
  (down by a few units) and restocks (0 back to some units). Each event carries the
  new absolute value, applied in timestamp order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

SKUS = {"S": 10_000, "M": 1_000_000, "L": 10_000_000}
STORE_ASSORTMENT = {"S": 2_000, "M": 20_000, "L": 20_000}
EVENTS = {"S": 10_000, "M": 100_000, "L": 1_000_000}
FIRST_PARTY = 0.8
NO_STOCK = 0.05
EXPLICIT_ZERO = 0.01
EVENT_WINDOW = timedelta(hours=1)


def _rng(seed: int, part: str) -> np.random.Generator:
    return np.random.default_rng([seed, sum(ord(c) * 31**i for i, c in enumerate(part)) % 2**32])


@dataclass
class Catalog:
    product: np.ndarray  # int64 product index per SKU
    weight: np.ndarray  # grams
    length: np.ndarray  # cm
    width: np.ndarray
    height: np.ndarray
    popularity: np.ndarray  # float, sums to 1
    owner: np.ndarray  # -1 first-party, else seller index

    def __len__(self) -> int:
        return len(self.weight)


def generate_catalog(n_skus: int, n_sellers: int, seed: int) -> Catalog:
    rng = _rng(seed, "catalog")
    variants = np.minimum(1 + rng.geometric(0.5, size=n_skus) - 1, 10)
    product = np.repeat(np.arange(n_skus), variants)[:n_skus]
    n_products = int(product[-1]) + 1

    weight_p = np.clip(rng.lognormal(np.log(600), 1.2, n_products), 20, 80_000).round().astype(np.int64)
    density = rng.lognormal(np.log(0.25), 0.8, n_products)  # g per cm³
    volume = weight_p / density
    ratios = rng.uniform(0.3, 1.0, (n_products, 2))  # width and height relative to length
    length_p = np.cbrt(volume / (ratios[:, 0] * ratios[:, 1]))
    dims = np.stack([length_p, length_p * ratios[:, 0], length_p * ratios[:, 1]], axis=1)
    dims = np.clip(np.ceil(dims), 1, 200).astype(np.int64)

    rank = rng.permutation(n_skus) + 1
    popularity = 1.0 / rank**0.9
    popularity /= popularity.sum()

    marketplace = rng.random(n_products) >= FIRST_PARTY
    seller_weights = 1.0 / np.arange(1, n_sellers + 1) ** 0.8 if n_sellers else np.array([])
    owner_p = np.full(n_products, -1, dtype=np.int64)
    if n_sellers:
        owner_p[marketplace] = rng.choice(n_sellers, size=int(marketplace.sum()), p=seller_weights / seller_weights.sum())

    return Catalog(
        product=product,
        weight=weight_p[product],
        length=dims[product, 0],
        width=dims[product, 1],
        height=dims[product, 2],
        popularity=popularity,
        owner=owner_p[product],
    )


@dataclass
class Stock:
    sku: np.ndarray  # SKU index
    location: np.ndarray  # location index
    available: np.ndarray


def generate_stock(cat: Catalog, kinds: list[str], scale: str, seed: int) -> Stock:
    """`kinds[i]` is the kind of location i ('dc', 'store', 'seller'); sellers in order of index."""
    rng = _rng(seed, "stock")
    n = len(cat)
    dcs = np.array([i for i, k in enumerate(kinds) if k == "dc"])
    stores = np.array([i for i, k in enumerate(kinds) if k == "store"])
    sellers = np.array([i for i, k in enumerate(kinds) if k == "seller"])
    stocked = rng.random(n) >= NO_STOCK
    first_party = (cat.owner < 0) & stocked

    # Popularity percentile in [0, 1): 1 is the most popular.
    pct = np.empty(n)
    pct[np.argsort(cat.popularity)] = np.arange(n) / n

    parts_sku, parts_loc, parts_qty = [], [], []

    # DCs: k = 1 + Binomial(DCs - 1, q). Pick k distinct DCs by shuffling DC order per SKU.
    fp = np.flatnonzero(first_party)
    # Long tail in one or two DCs, only the most popular spread widely: q = 0.02 + 0.3 × pct³.
    k = 1 + rng.binomial(len(dcs) - 1, 0.02 + 0.3 * pct[fp] ** 3)
    for lo in range(0, len(fp), 1_000_000):  # in chunks: a (SKUs × DCs) matrix for 8M SKUs is too big
        chunk = slice(lo, lo + 1_000_000)
        order = np.argsort(rng.random((len(fp[chunk]), len(dcs))), axis=1)
        take = np.arange(len(dcs))[None, :] < k[chunk][:, None]
        rows, cols = np.nonzero(take)
        parts_sku.append(fp[chunk][rows])
        parts_loc.append(dcs[order[rows, cols]])
        parts_qty.append(np.clip(rng.lognormal(np.log(20), 1.2, len(rows)), 1, 5000).astype(np.int64))

    # Stores: popularity-weighted samples of first-party SKUs, without replacement,
    # among the 10 × assortment most popular (Efraimidis-Spirakis: top-k of u^(1/w),
    # compared as log(u)/w so tiny weights don't underflow to 0).
    assortment = min(STORE_ASSORTMENT[scale], len(fp))
    pool = fp[np.argsort(-cat.popularity[fp], kind="stable")[: 10 * assortment]]
    w = cat.popularity[pool] / cat.popularity[pool].sum()
    for s in stores:
        keys = np.log(rng.random(len(pool))) / w
        picked = pool[np.argpartition(-keys, assortment - 1)[:assortment]]
        parts_sku.append(np.sort(picked))
        parts_loc.append(np.full(assortment, s))
        parts_qty.append(rng.integers(1, 11, assortment))

    # Marketplace SKUs: only at their seller.
    mp = np.flatnonzero((cat.owner >= 0) & stocked)
    if len(mp):
        parts_sku.append(mp)
        parts_loc.append(sellers[cat.owner[mp]])
        parts_qty.append(rng.integers(1, 51, len(mp)))

    sku = np.concatenate(parts_sku)
    loc = np.concatenate(parts_loc)
    qty = np.concatenate(parts_qty)
    qty[rng.random(len(qty)) < EXPLICIT_ZERO] = 0
    order = np.lexsort((loc, sku))
    return Stock(sku[order], loc[order], qty[order])


@dataclass
class Events:
    ts: np.ndarray  # datetime64[ms], UTC
    row: np.ndarray  # index into the stock arrays
    available: np.ndarray  # new absolute value


def generate_events(cat: Catalog, stock: Stock, n: int, start: datetime, seed: int, part: str = "events") -> Events:
    rng = _rng(seed, part)
    w = cat.popularity[stock.sku]
    rows = rng.choice(len(stock.sku), size=n, p=w / w.sum())
    offsets = np.sort(rng.integers(0, int(EVENT_WINDOW.total_seconds() * 1000), n))
    ts = np.datetime64(start.replace(tzinfo=None) - (start.utcoffset() or timedelta()), "ms") + offsets.astype("timedelta64[ms]")

    current = stock.available.copy()
    new = np.empty(n, dtype=np.int64)
    u = rng.random(n)
    sold = rng.integers(1, 4, n)
    restock = rng.integers(5, 51, n)
    for i, r in enumerate(rows):  # sequential: each event depends on the previous value
        c = current[r]
        if c == 0:
            v = restock[i]
        elif u[i] < 0.3:
            v = 0
        else:
            v = max(0, c - sold[i])
        current[r] = v
        new[i] = v
    return Events(ts, rows, new)
