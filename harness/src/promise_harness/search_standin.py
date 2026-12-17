"""#38: the shop's search stand-in for Phase 6 (docs/search-protocol.md, section 2).

OpenSearch 3.10.1, single node in Docker, fixed heap (4 GB at M, 8 GB at L, 1 GB at S),
built once per dataset, the same for every candidate. Index `items`, one document per SKU:

    {"sku": <row in skus.parquet>, "rank": <0 = most relevant>, "q": ["q-00000012", ...]}

`sku` is an integer so candidates can filter it with Roaring bitmaps (`terms` with
`value_type: bitmap`); `rank` is the relevance order, so "relevance" is `rank` ascending.
There's no text: a query is a `term` filter on `q`. The data directory lives in
data/search/<dataset>/ and is reused by `up` without re-indexing.

The heap doesn't change the index, so `--heap` may build or try it with less on a small
machine (a laptop's Docker VM can't hold 8 GB at L); measured runs use the protocol's heap.

    uv run python -m promise_harness search build M-7     # index, verify, stop
    uv run python -m promise_harness search up M-7        # start on the built index
    uv run python -m promise_harness search down
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

IMAGE = "opensearchproject/opensearch:3.10.1"
CONTAINER = "dp-search"
PORT = 19300
URL = f"http://127.0.0.1:{PORT}"
INDEX = "items"
HEAP = {"S": "1g", "M": "4g", "L": "8g", "golden": "1g"}
BULK_DOCS = 20_000
MAPPING = {
    "settings": {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1"},
    "mappings": {
        "dynamic": "strict",
        "properties": {"sku": {"type": "integer"}, "rank": {"type": "integer"}, "q": {"type": "keyword"}},
    },
}


def request(method: str, path: str, body: object = None, ndjson: bool = False, timeout: float = 600) -> dict:
    data = None
    if body is not None:
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    r = urllib.request.Request(
        URL + path, data=data, method=method,
        headers={"Content-Type": "application/x-ndjson" if ndjson else "application/json"},
    )
    # A search the candidate overloaded answers 429 (circuit breaker) for a while after the
    # load stops: the harness's own calls wait for it instead of failing the run (#42).
    for attempt in range(30):
        try:
            with urllib.request.urlopen(r, timeout=timeout) as f:
                return json.loads(f.read())
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 29:
                raise
            time.sleep(2)
    raise AssertionError("unreachable")


def data_dir(root: Path, dataset: str) -> Path:
    return root / "data" / "search" / dataset


def down() -> None:
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)


def up(root: Path, dataset: str, heap: str | None = None, fresh: bool = False) -> None:
    """Start the container on data/search/<dataset> and wait for the index (or the node, if fresh)."""
    d = data_dir(root, dataset)
    if not fresh and not (d / "standin.json").exists():
        raise SystemExit(f"no stand-in built for {dataset}: run `search build {dataset}` first")
    scale = json.loads((root / "data" / "generated" / dataset / "manifest.json").read_text())["scale"]
    heap = heap or HEAP[scale]
    down()
    (d / "opensearch").mkdir(parents=True, exist_ok=True)
    (d / "opensearch").chmod(0o777)  # OpenSearch runs as uid 1000 in the container; the host user may not be
    subprocess.run(
        [
            "docker", "run", "-d", "--name", CONTAINER, "-p", f"127.0.0.1:{PORT}:9200",
            "-e", "discovery.type=single-node", "-e", "DISABLE_SECURITY_PLUGIN=true",
            "-e", "DISABLE_INSTALL_DEMO_CONFIG=true", "-e", f"OPENSEARCH_JAVA_OPTS=-Xms{heap} -Xmx{heap}",
            "-v", f"{(d / 'opensearch').resolve()}:/usr/share/opensearch/data", IMAGE,
        ],
        check=True, capture_output=True,
    )
    deadline = time.time() + 300
    path = "/_cluster/health" if fresh else f"/_cluster/health/{INDEX}?wait_for_status=green&timeout=5s"
    while time.time() < deadline:
        try:
            if request("GET", path, timeout=10).get("status") in ("green", "yellow" if fresh else "green"):
                return
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        time.sleep(1)
    logs = subprocess.run(["docker", "logs", "--tail", "30", CONTAINER], capture_output=True, text=True)
    raise SystemExit(f"the search stand-in didn't come up in 5 minutes:\n{logs.stdout}{logs.stderr}")


def _documents(dataset: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """Per SKU row: rank, and its query numbers (rows grouped by SKU, via offsets)."""
    relevance = pq.read_table(dataset / "skus.parquet", columns=["relevance"])["relevance"].to_numpy()
    n = len(relevance)
    rank = (n - 1 - relevance).astype(np.int64)
    terms = pq.read_table(dataset / "search_terms.parquet")
    sku, query = terms["sku"].to_numpy(), terms["query"].to_numpy()
    by = np.argsort(sku, kind="stable")  # terms are sorted by query, so each SKU's queries stay ascending
    start = np.concatenate([[0], np.cumsum(np.bincount(sku, minlength=n))])
    tokens = pq.read_table(dataset / "search_queries.parquet", columns=["id"])["id"].to_pylist()
    return rank, query[by], start, tokens


def _bulk_body(lo: int, hi: int, rank: np.ndarray, queries: np.ndarray, start: np.ndarray, quoted: list[str]) -> str:
    lines = []
    for i in range(lo, hi):
        q = ",".join(quoted[t] for t in queries[start[i] : start[i + 1]])
        lines.append(f'{{"index":{{"_id":"{i}"}}}}\n{{"sku":{i},"rank":{rank[i]},"q":[{q}]}}')
    return "\n".join(lines) + "\n"


def verify(dataset: Path, samples: int = 40, page: int = 100) -> list[str]:
    """The index answers each sampled token with exactly its SKUs: count, and the first page by rank."""
    q = pq.read_table(dataset / "search_queries.parquet", columns=["id", "skus"])
    tokens, sizes = q["id"].to_pylist(), q["skus"].to_numpy()
    start = np.concatenate([[0], np.cumsum(sizes)])
    rows = pq.read_table(dataset / "search_terms.parquet", columns=["sku"])["sku"].to_numpy()
    relevance = pq.read_table(dataset / "skus.parquet", columns=["relevance"])["relevance"].to_numpy()
    rng = np.random.default_rng(0)
    picks = sorted(set(rng.choice(len(tokens), min(samples, len(tokens)), replace=False).tolist()) | {int(np.argmax(sizes))})
    problems = []
    for i in picks:
        want = rows[start[i] : start[i + 1]]
        want = want[np.argsort(-relevance[want], kind="stable")][:page].tolist()
        r = request("POST", f"/{INDEX}/_search", {
            "size": page, "track_total_hits": True, "sort": [{"rank": "asc"}], "_source": False,
            "docvalue_fields": ["sku"], "query": {"bool": {"filter": [{"term": {"q": tokens[i]}}]}},
        })
        got = [h["fields"]["sku"][0] for h in r["hits"]["hits"]]
        if r["hits"]["total"]["value"] != sizes[i] or got != want:
            problems.append(f"{tokens[i]}: total {r['hits']['total']['value']} (want {sizes[i]}), first page {'ok' if got == want else 'differs'}")
    return problems


def build(root: Path, dataset: str, threads: int = 4, heap: str | None = None) -> dict:
    src = root / "data" / "generated" / dataset
    d = data_dir(root, dataset)
    down()
    if d.exists():
        subprocess.run(["rm", "-rf", str(d)], check=True)
    d.mkdir(parents=True)
    t0 = time.perf_counter()
    up(root, dataset, heap=heap, fresh=True)
    request("PUT", f"/{INDEX}", MAPPING)

    rank, queries, start, tokens = _documents(src)
    quoted = [json.dumps(t) for t in tokens]
    n = len(rank)

    def send(lo: int) -> None:
        r = request("POST", f"/{INDEX}/_bulk", _bulk_body(lo, min(lo + BULK_DOCS, n), rank, queries, start, quoted), ndjson=True)
        if r.get("errors"):
            raise RuntimeError(json.dumps(r)[:500])

    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(send, range(0, n, BULK_DOCS)))
    t_index = time.perf_counter() - t0
    request("POST", f"/{INDEX}/_refresh")
    request("POST", f"/{INDEX}/_forcemerge?max_num_segments=1", timeout=7200)
    request("PUT", f"/{INDEX}/_settings", {"index": {"refresh_interval": "1s"}})
    count = request("GET", f"/{INDEX}/_count")["count"]
    problems = [] if count == n else [f"{count} documents, want {n}"]
    problems += verify(src)
    stats = request("GET", f"/{INDEX}/_stats/store")["indices"][INDEX]["primaries"]["store"]["size_in_bytes"]
    manifest = json.loads((src / "manifest.json").read_text())
    doc = {
        "dataset": dataset,
        "image": IMAGE,
        "heap_while_building": heap or HEAP[manifest["scale"]],
        "documents": count,
        "terms": int(len(queries)),
        "index_bytes": stats,
        "index_seconds": round(t_index, 1),
        "total_seconds": round(time.perf_counter() - t0, 1),
        "search_terms_sha256": manifest.get("files", {}).get("search_terms.parquet"),
        "problems": problems,
    }
    down()
    if not problems:
        (d / "standin.json").write_text(json.dumps(doc, indent=2) + "\n")
    return doc


def _own(name: str) -> bool:
    """An index a candidate added: not `items`, not a system index, not OpenSearch's own
    query-insights log (top_queries-*)."""
    return name != INDEX and not name.startswith((".", "top_queries-"))


def reset() -> list[str]:
    """Before a fresh candidate start: drop every index a candidate added, so each start
    builds its own (W4 stays honest). Returns what was dropped."""
    names = [i["index"] for i in request("GET", "/_cat/indices?format=json&expand_wildcards=all")]
    extra = [n for n in names if _own(n)]
    for n in extra:
        request("DELETE", f"/{n}")
    return extra


def footprint() -> dict:
    """Stand-in memory (container RSS, as docker reports it), `items` intact, and the size of
    indexes the candidate added: protocol section 7 (search memory) and section 2 (no changes to items)."""
    from .procs import docker_memory

    rows = request("GET", "/_cat/indices?format=json&bytes=b&expand_wildcards=all")
    own = {r["index"]: int(r["store.size"] or 0) for r in rows if _own(r["index"])}
    items = next(r for r in rows if r["index"] == INDEX)
    nodes = request("GET", "/_nodes/stats/indices/search")["nodes"].values()
    return {
        "query_total": sum(n["indices"]["search"]["query_total"] for n in nodes),
        "memory_bytes": docker_memory([CONTAINER]),
        "items_docs": int(items["docs.count"]),
        "items_deleted": int(items["docs.deleted"]),
        "candidate_indexes_bytes": sum(own.values()),
        "candidate_indexes": sorted(own),
    }


def warm(dataset: Path) -> float:
    """Every query token once, first page by rank with an exact total: the stand-in's own
    caches fill before its memory is taken 'alone', so they aren't charged to a candidate."""
    tokens = pq.read_table(dataset / "search_queries.parquet", columns=["id"])["id"].to_pylist()
    t0 = time.perf_counter()
    for t in tokens:
        request("POST", f"/{INDEX}/_search", {
            "size": 48, "track_total_hits": True, "sort": [{"rank": "asc"}], "_source": False,
            "docvalue_fields": ["sku"], "query": {"bool": {"filter": [{"term": {"q": t}}]}},
        })
    return round(time.perf_counter() - t0, 1)
