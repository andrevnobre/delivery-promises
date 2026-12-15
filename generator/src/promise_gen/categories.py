"""#14: leaf categories, relevance scores and category traffic. Benchmark protocol, section 3.

Categories
- Every SKU is in one leaf category; the variants of a product share it.
- Target sizes are Zipf-like, size(r) = largest × r^-a, from the largest category down to the
  smallest, with `a` solved so the sizes add up to the catalog. At L: 200,000 down to 100 SKUs.
  Smaller scales keep the same shape with sizes scaled by catalog size (M: 20,000 down to 10).
- Products are shuffled and laid end to end; a product goes to the category whose slice of
  that line holds its first SKU. Realized sizes are within one product of the target.
- Category ids are in order of size: c-00000000 is the largest.

Relevance
- A fixed score per SKU: popularity times log-normal noise, so popular SKUs tend to rank
  first but not always. Stored as an integer rank over the whole catalog (0 .. n-1, higher
  first, no ties), so every candidate orders a category the same way without float issues.

Traffic
- Each category gets a weight for the workload generator: Zipf over size rank (1 / rank),
  so larger categories are browsed more often.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .catalog import Catalog, _rng

L_SKUS = 10_000_000
LARGEST = 200_000  # at L
SMALLEST = 100  # at L
RELEVANCE_NOISE = 0.5  # sigma of the log-normal noise on popularity
TRAFFIC_EXPONENT = 1.0


@dataclass
class Categories:
    sku_category: np.ndarray  # int64 category index per SKU
    relevance: np.ndarray  # int64 per SKU, unique, higher = more relevant
    sizes: np.ndarray  # SKUs per category, in category order (largest first)
    traffic: np.ndarray  # float per category, sums to 1

    def __len__(self) -> int:
        return len(self.sizes)


def _exponent(n: int, largest: float, smallest: float) -> float:
    """Zipf exponent `a` so that sum(largest × r^-a for r while size ≥ smallest) ≈ n. Bisection."""

    def total(a: float) -> float:
        k = int((largest / smallest) ** (1 / a))
        return float((largest * np.arange(1, k + 1, dtype=np.float64) ** -a).sum())

    lo, hi = 0.3, 3.0  # total() is decreasing in a
    for _ in range(60):
        mid = (lo + hi) / 2
        if total(mid) > n:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def target_sizes(n: int) -> np.ndarray:
    """Category sizes for a catalog of n SKUs, largest first, summing exactly to n."""
    f = n / L_SKUS
    largest, smallest = LARGEST * f, max(SMALLEST * f, 1.0)
    a = _exponent(n, largest, smallest)
    k = int((largest / smallest) ** (1 / a))
    raw = largest * np.arange(1, k + 1, dtype=np.float64) ** -a
    raw *= n / raw.sum()
    sizes = np.maximum(np.floor(raw).astype(np.int64), 1)
    # Largest remainder for what flooring lost (or trim the smallest if the ones overshot).
    short = n - int(sizes.sum())
    if short > 0:
        sizes[np.argsort(-(raw - np.floor(raw)), kind="stable")[:short]] += 1
    while short < 0:
        cut = min(-short, int((sizes > 1).sum()))
        sizes[np.flatnonzero(sizes > 1)[-cut:]] -= 1
        short += cut
    return sizes


def generate_categories(cat: Catalog, seed: int) -> Categories:
    n = len(cat)
    rng = _rng(seed, "categories")
    targets = target_sizes(n)

    # Lay shuffled products end to end; each lands where its first SKU falls.
    n_products = int(cat.product[-1]) + 1
    variants = np.bincount(cat.product, minlength=n_products)
    order = rng.permutation(n_products)
    first_sku = np.empty(n_products, dtype=np.int64)
    first_sku[order] = np.concatenate([[0], np.cumsum(variants[order])[:-1]])
    bounds = np.cumsum(targets)
    product_cat = np.searchsorted(bounds, first_sku, side="right")

    # Re-rank by realized size (a tiny target can end up empty), largest first.
    sizes = np.bincount(product_cat[cat.product], minlength=len(targets))
    rank = np.argsort(-sizes, kind="stable")
    rank = rank[sizes[rank] > 0]
    new_index = np.full(len(targets), -1, dtype=np.int64)
    new_index[rank] = np.arange(len(rank))
    sku_category = new_index[product_cat[cat.product]]
    sizes = sizes[rank]

    score = cat.popularity * _rng(seed, "relevance").lognormal(0.0, RELEVANCE_NOISE, n)
    relevance = np.empty(n, dtype=np.int64)
    relevance[np.argsort(score, kind="stable")] = np.arange(n)

    traffic = 1.0 / np.arange(1, len(sizes) + 1, dtype=np.float64) ** TRAFFIC_EXPONENT
    traffic /= traffic.sum()
    return Categories(sku_category, relevance, sizes, traffic)
