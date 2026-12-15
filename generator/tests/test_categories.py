import numpy as np
import pytest

from promise_gen.catalog import generate_catalog
from promise_gen.categories import generate_categories, target_sizes


@pytest.mark.parametrize("n", [10_000, 1_000_000, 10_000_000])
def test_target_sizes_follow_the_protocol(n):
    sizes = target_sizes(n)
    assert sizes.sum() == n
    assert (np.diff(sizes) <= 0).all()
    f = n / 10_000_000
    assert sizes[0] == round(200_000 * f)
    assert sizes[-1] >= max(1, round(100 * f)) - 1


@pytest.fixture(scope="module")
def world():
    cat = generate_catalog(200_000, n_sellers=3, seed=1)
    return cat, generate_categories(cat, seed=1)


def test_every_sku_in_one_category_with_its_variants(world):
    cat, cats = world
    assert len(cats.sku_category) == len(cat)
    assert (cats.sku_category >= 0).all() and (cats.sku_category < len(cats)).all()
    assert (np.bincount(cats.sku_category, minlength=len(cats)) == cats.sizes).all()
    pairs = np.unique(np.stack([cat.product, cats.sku_category]), axis=1)
    assert pairs.shape[1] == len(np.unique(cat.product))


def test_sizes_are_close_to_target_and_ordered(world):
    cat, cats = world
    assert (np.diff(cats.sizes) <= 0).all() and cats.sizes.min() > 0
    assert abs(cats.sizes[0] - target_sizes(len(cat))[0]) <= 10  # within one product


def test_relevance_is_a_permutation_that_follows_popularity(world):
    cat, cats = world
    assert (np.sort(cats.relevance) == np.arange(len(cat))).all()
    # The head stays on top; in the tail, where popularities are nearly equal, noise reshuffles a lot.
    corr = np.corrcoef(np.argsort(np.argsort(cat.popularity)), cats.relevance)[0, 1]
    assert 0.7 < corr < 0.95
    top = np.argsort(-cat.popularity)[:1000]
    assert np.median(cats.relevance[top]) > 0.99 * len(cat)


def test_traffic_favours_large_categories(world):
    _, cats = world
    assert abs(cats.traffic.sum() - 1) < 1e-12
    assert (np.diff(cats.traffic) < 0).all()


def test_same_seed_same_categories():
    cat = generate_catalog(20_000, n_sellers=3, seed=5)
    a, b = generate_categories(cat, 5), generate_categories(cat, 5)
    assert (a.sku_category == b.sku_category).all() and (a.relevance == b.relevance).all()
