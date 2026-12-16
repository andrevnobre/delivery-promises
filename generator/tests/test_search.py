import numpy as np

from promise_gen.search import QUERIES, SMALLEST, generate_queries


def _inputs(n=20_000, n_cats=200, seed=3):
    rng = np.random.default_rng(seed)
    sku_category = np.sort(rng.integers(0, n_cats, n))
    traffic = 1.0 / np.arange(1, n_cats + 1)
    traffic /= traffic.sum()
    popularity = 1.0 / (rng.permutation(n) + 1) ** 0.9
    return sku_category, traffic, popularity / popularity.sum()


def test_shape():
    sku_category, traffic, popularity = _inputs()
    q, results = generate_queries(sku_category, traffic, popularity, seed=7)
    assert len(results) == QUERIES
    assert q.kind.count("clustered") == q.kind.count("scattered") == QUERIES // 2
    assert np.isclose(q.traffic.sum(), 1.0)
    assert sorted(np.rint(1 / (q.traffic / q.traffic.max())).astype(int)) == list(range(1, QUERIES + 1))
    assert q.sizes.min() >= SMALLEST and q.sizes.max() <= 2_000
    for size, r in zip(q.sizes, results):
        assert len(r) == size
        assert (np.diff(r) > 0).all()  # sorted, no duplicates
        assert r[0] >= 0 and r[-1] < len(sku_category)


def test_clustered_takes_whole_categories_but_one():
    sku_category, traffic, popularity = _inputs()
    counts = np.bincount(sku_category)
    q, results = generate_queries(sku_category, traffic, popularity, seed=7)
    for kind, r in zip(q.kind, results):
        if kind != "clustered":
            continue
        cats, got = np.unique(sku_category[r], return_counts=True)
        assert (got < counts[cats]).sum() <= 1


def test_scattered_follows_popularity():
    sku_category, traffic, popularity = _inputs()
    q, results = generate_queries(sku_category, traffic, popularity, seed=7)
    small = [r for k, s, r in zip(q.kind, q.sizes, results) if k == "scattered" and s <= 100]
    hits = np.concatenate(small)
    # Drawn by popularity: the top 1% of SKUs are far more common than 1% of draws.
    top = np.argsort(-popularity)[: len(popularity) // 100]
    assert np.isin(hits, top).mean() > 0.2


def test_deterministic():
    a = generate_queries(*_inputs(), seed=7)
    b = generate_queries(*_inputs(), seed=7)
    assert all((x == y).all() for x, y in zip(a[1], b[1]))
    c = generate_queries(*_inputs(), seed=8)
    assert not all(len(x) == len(y) and (x == y).all() for x, y in zip(a[1], c[1]))
