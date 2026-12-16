"""#37: synthetic search queries. Search protocol, section 4.

The shop's search is a stand-in with no text: a query is one token (q-00000000), and the
SKUs it matches are fixed here.

Queries
- 2,000 per dataset. Result set sizes are log-uniform from 10 SKUs up to 10% of the catalog.
- Half clustered, half scattered, in random order.
  - Clustered: categories drawn by traffic (without replacement) until they hold enough
    SKUs; all of them are taken, and a uniform random subset of the last one fills the size.
  - Scattered: SKUs drawn across the whole catalog by popularity, without replacement.
- Traffic: Zipf (1 / rank) over a random order of queries, independent of size, so broad
  and narrow queries are both common.

Written as search_queries.parquet (id, kind, skus, traffic_weight) and
search_terms.parquet (query, sku), both as integer indexes: query i is q-{i:08d}, sku j is
row j of skus.parquet (sku-{j:08d}). Terms are sorted by query, then sku.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .catalog import _rng

QUERIES = 2_000
SMALLEST = 10
LARGEST_SHARE = 0.10
TRAFFIC_EXPONENT = 1.0
TERM_SCHEMA = pa.schema([("query", pa.int32()), ("sku", pa.int32())])


@dataclass
class Queries:
    kind: list[str]  # 'clustered' or 'scattered'
    sizes: np.ndarray  # int64 SKUs per query
    traffic: np.ndarray  # float per query, sums to 1


def query_sizes(n_skus: int, rng: np.random.Generator, n: int = QUERIES) -> np.ndarray:
    hi = max(SMALLEST, int(LARGEST_SHARE * n_skus))
    return np.rint(np.exp(rng.uniform(np.log(SMALLEST), np.log(hi), n))).astype(np.int64)


def _clustered(size: int, members: list[np.ndarray], traffic: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    # Categories in a traffic-weighted random order: exponential keys / weight, smallest first.
    order = np.argsort(rng.exponential(size=len(traffic)) / traffic, kind="stable")
    sizes = np.fromiter((len(members[c]) for c in order), np.int64, count=len(order))
    k = int(np.searchsorted(np.cumsum(sizes), size))  # categories taken whole: order[:k]
    parts = [members[c] for c in order[:k]]
    rest = size - int(sizes[:k].sum())
    if rest:
        parts.append(rng.choice(members[order[k]], size=rest, replace=False))
    return np.sort(np.concatenate(parts))


def _scattered(size: int, cdf: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    # Successive draws by popularity: draw with replacement and keep first appearances,
    # which is the same as drawing without replacement one at a time.
    seen = np.empty(0, dtype=np.int64)
    draws = np.empty(0, dtype=np.int64)
    while len(seen) < size:
        more = np.searchsorted(cdf, rng.random(2 * (size - len(seen)) + 16), side="right")
        draws = np.concatenate([draws, np.minimum(more, len(cdf) - 1)])
        uniq, first = np.unique(draws, return_index=True)
        seen = uniq[np.argsort(first, kind="stable")]
    return np.sort(seen[:size])


def generate_queries(
    sku_category: np.ndarray, traffic: np.ndarray, popularity: np.ndarray, seed: int
) -> tuple[Queries, list[np.ndarray]]:
    rng = _rng(seed, "search")
    n = len(sku_category)
    sizes = query_sizes(n, rng)
    kind = np.array(["clustered"] * (QUERIES // 2) + ["scattered"] * (QUERIES - QUERIES // 2))
    kind = kind[rng.permutation(QUERIES)]
    rank = rng.permutation(QUERIES) + 1
    weight = 1.0 / rank**TRAFFIC_EXPONENT
    weight /= weight.sum()

    by_cat = np.argsort(sku_category, kind="stable")
    bounds = np.cumsum(np.bincount(sku_category, minlength=len(traffic)))
    members = np.split(by_cat, bounds[:-1])
    cdf = np.cumsum(popularity)
    cdf /= cdf[-1]

    results = [
        _clustered(int(s), members, traffic, rng) if k == "clustered" else _scattered(int(s), cdf, rng)
        for s, k in zip(sizes, kind)
    ]
    return Queries(list(kind), sizes, weight), results


def write_queries(out: Path, popularity: np.ndarray, seed: int) -> dict[str, int]:
    """Reads categories from skus.parquet / categories.parquet in `out`, writes the two search files."""
    def number(col: pa.ChunkedArray) -> np.ndarray:  # c-00000012 -> 12
        return pc.cast(pc.utf8_slice_codeunits(col, 2), pa.int64()).to_numpy()

    cats = pq.read_table(out / "categories.parquet", columns=["id", "traffic_weight"])
    assert (number(cats.column("id")) == np.arange(len(cats))).all()  # ids are c-{i:08d} in order
    sku_category = number(pq.read_table(out / "skus.parquet", columns=["category"]).column("category"))
    traffic = cats.column("traffic_weight").to_numpy()

    q, results = generate_queries(sku_category, traffic, popularity, seed)
    pq.write_table(
        pa.table(
            {
                "id": pa.array([f"q-{i:08d}" for i in range(len(results))], pa.string()),
                "kind": pa.array(q.kind, pa.string()),
                "skus": pa.array(q.sizes, pa.int64()),
                "traffic_weight": pa.array(q.traffic, pa.float64()),
            }
        ),
        out / "search_queries.parquet",
        compression="zstd",
    )
    n_terms = 0
    with pq.ParquetWriter(out / "search_terms.parquet", TERM_SCHEMA, compression="zstd") as writer:
        for i, r in enumerate(results):
            writer.write_table(
                pa.table({"query": np.full(len(r), i, dtype=np.int32), "sku": r.astype(np.int32)}, schema=TERM_SCHEMA)
            )
            n_terms += len(r)
    return {"search_queries": len(results), "search_terms": n_terms}
