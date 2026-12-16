"""#16: workload files, generated once per (scale, seed) and shared by every candidate.

Protocol section 4; layout and file formats in docs/workloads.md.

    w1-0025.tsv .. w1-0800.tsv   W1: one open-loop schedule per offered rate (send time, body)
    correctness.jsonl            sampled W1 queries for the correctness check
    w2-events.tsv                W2: stock event batches, time-compressed ×10
    w2-probes.jsonl              W2: probe queries whose answer an event changes
    w3-post.parquet              W3: replacement tables for the post carrier
    w3-probes.jsonl              W3: queries whose page the new tables change
    manifest.json                parameters, counts and SHA-256 of every file
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from promise_gen.sources import load_municipalities
from promise_ref.local import LocalOracle, Where
from promise_ref.oracle import Promise

FORMAT_VERSION = 1
DAY_START = datetime.fromisoformat("2027-03-08T08:00:00-03:00")  # Monday, São Paulo
SAO_PAULO = timezone(timedelta(hours=-3))  # no daylight saving time in Brazil since 2019
RUN_US = 360_000_000  # warm-up (60 s) + measurement (300 s): the clock covers one day over this
WARMUP_US = 60_000_000
RATES = (25, 50, 100, 200, 400, 800)
PAGE = 48
CORRECTNESS = {"S": 500, "M": 5_000, "L": 2_000}
COMPRESSION = 10  # W2 replays one hour of events in six minutes
BATCH_US = 100_000  # W2 events go out in batches every 100 ms
W2_PROBES = {"S": 50, "M": 200, "L": 200}
W2_QUIET_US = 30_000_000  # no other event for the probed SKU within ±30 s
W3_SERVICE = "post"  # the largest carrier: 73% of rate rows at L
W3_SUBMIT_US = 120_000_000  # the new tables are submitted 2 minutes into a W1 run
W3_PROBES = {"S": 50, "M": 100, "L": 100}


def _rng(seed: int, part: str) -> np.random.Generator:
    return np.random.default_rng([seed, sum(ord(c) * 31**i for i, c in enumerate(part)) % 2**32])


def clock(at_us: int) -> str:
    """The simulated `now` at a send time: one day from Monday 08:00 over a run."""
    t = DAY_START + timedelta(microseconds=at_us * (86_400_000_000 / RUN_US))
    return t.astimezone(SAO_PAULO).replace(microsecond=0).isoformat()


def body(q: dict) -> str:
    return json.dumps(q, separators=(",", ":"))


def item(sku: str, p: Promise, methods: list[str] | None = None) -> dict:
    """One page item, as in the candidate interface."""
    shown = {m.value: {"tier": mp.tier, "price": mp.price} for m, mp in p.methods.items() if methods is None or m.value in methods}
    return {"sku": sku, "best_tier": p.best_tier() if methods is None else p.best_tier(m for m in p.methods if m.value in methods), "methods": shown}


@dataclass
class World:
    """What the workload draws from: lists of SKUs in relevance order (categories or, with
    `search`, search query tokens: docs/search-protocol.md section 6) and destinations."""

    directory: Path
    cat_ids: np.ndarray  # list ids: categories largest first, or query tokens
    traffic: np.ndarray
    cat_start: np.ndarray  # offsets into `ordered` per list
    ordered: np.ndarray  # SKU rows grouped by list, relevance descending within
    key: str  # "category" or "search": the field a /listing body names the list with
    sku_relevance: np.ndarray
    sku_ids: pa.Array
    muni_ranges: list[np.ndarray]  # per municipality: (n, 2) key ranges
    muni_weight: np.ndarray

    @classmethod
    def load(cls, directory: Path, raw_dir: Path, search: bool = False) -> World:
        sk = pq.read_table(directory / "skus.parquet", columns=["id", "category", "relevance"])
        rel = sk["relevance"].to_numpy()
        if search:
            q = pq.read_table(directory / "search_queries.parquet")
            cat_ids = q["id"].to_numpy(zero_copy_only=False)
            traffic = q["traffic_weight"].to_numpy()
            cat_start = np.concatenate([[0], np.cumsum(q["skus"].to_numpy())])
            ordered = pq.read_table(directory / "search_terms.parquet", columns=["sku"])["sku"].to_numpy().astype(np.int64)
            for a, b in zip(cat_start[:-1], cat_start[1:]):  # each token's SKUs by relevance, descending
                ordered[a:b] = ordered[a:b][np.argsort(-rel[ordered[a:b]], kind="stable")]
        else:
            cats = pq.read_table(directory / "categories.parquet")
            cat_ids = cats["id"].to_numpy(zero_copy_only=False)
            traffic = cats["traffic_weight"].to_numpy()
            cat_index = pc.index_in(sk["category"], cats["id"]).to_numpy(zero_copy_only=False).astype(np.int64)
            ordered = np.lexsort((-rel, cat_index))
            cat_start = np.concatenate([[0], np.cumsum(np.bincount(cat_index, minlength=len(cat_ids)))])

        ranges = pq.read_table(directory / "area_ranges.parquet").to_pydict()
        by_area = defaultdict(list)
        for a, s, e in zip(ranges["area"], ranges["key_start"], ranges["key_end"]):
            by_area[a].append((s, e))
        pop = {m.ibge_code: m.population or 1 for m in load_municipalities(raw_dir)}
        areas = sorted(by_area)
        return cls(
            directory,
            cat_ids,
            traffic,
            cat_start,
            ordered,
            "search" if search else "category",
            rel,
            sk["id"].combine_chunks(),
            [np.array(by_area[a], dtype=np.int64) for a in areas],
            np.array([pop[a] for a in areas], dtype=np.float64),
        )

    def category_skus(self, c: int, n: int | None = None) -> list[str]:
        """SKU ids of list c in relevance order (the first n)."""
        rows = self.ordered[self.cat_start[c] : self.cat_start[c + 1]][:n]
        return self.sku_ids.take(pa.array(rows)).to_pylist()

    def postal_codes(self, rng: np.random.Generator, n: int) -> list[str]:
        """Municipality by population, key uniform over its ranges."""
        munis = rng.choice(len(self.muni_weight), size=n, p=self.muni_weight / self.muni_weight.sum())
        u = rng.random(n)
        out = []
        for m, x in zip(munis, u):
            r = self.muni_ranges[m]
            sizes = r[:, 1] - r[:, 0] + 1
            k = int(x * sizes.sum())
            i = int(np.searchsorted(np.cumsum(sizes), k, side="right"))
            out.append(f"{int(r[i, 0] + k - (np.cumsum(sizes)[i - 1] if i else 0)):08d}")
        return out

    def queries(self, rng: np.random.Generator, n: int) -> list[dict]:
        """n W1 queries without `now`: category, postal code, filters, sort, page (protocol section 4)."""
        cats = rng.choice(len(self.cat_ids), size=n, p=self.traffic)
        codes = self.postal_codes(rng, n)
        f = rng.random(n)
        tiers = rng.integers(0, 3, n)
        fastest = rng.random(n) < 0.15
        p = rng.random(n)
        pages = np.where(p < 0.80, 1, np.where(p < 0.95, rng.integers(2, 6, n), rng.integers(6, 21, n)))
        out = []
        for i in range(n):
            q = {self.key: str(self.cat_ids[cats[i]]), "postal_code": codes[i]}
            # 65% none, 20% max_tier, 10% methods, 5% both (amendment 1 in the protocol).
            if 0.65 <= f[i] < 0.85 or f[i] >= 0.95:
                q["max_tier"] = int(tiers[i])
            if 0.85 <= f[i]:
                q["methods"] = ["express", "same_day"]
            q |= {"sort": "fastest" if fastest[i] else "relevance", "offset": int((pages[i] - 1) * PAGE), "limit": PAGE}
            out.append(q)
        return out

    def where_is(self, sku: str, rng: np.random.Generator) -> tuple[int, int] | None:
        """(list index, position in its relevance order). A SKU is in one category; with search it
        can be in many tokens, and one is drawn by traffic (None if no token holds it)."""
        at = np.flatnonzero(self.ordered == pc.index(self.sku_ids, sku).as_py())
        if len(at) == 0:
            return None
        lists = np.searchsorted(self.cat_start, at, side="right") - 1
        k = 0 if len(at) == 1 else int(rng.choice(len(at), p=self.traffic[lists] / self.traffic[lists].sum()))
        return int(lists[k]), int(at[k] - self.cat_start[lists[k]])


def _write_lines(path: Path, lines) -> int:
    n = 0
    with path.open("w") as f:
        for line in lines:
            f.write(line + "\n")
            n += 1
    return n


def poisson_schedule(rng: np.random.Generator, rate: float, horizon_us: int) -> np.ndarray:
    gaps = rng.exponential(1e6 / rate, size=int(rate * horizon_us / 1e6 * 1.2) + 100)
    at = np.cumsum(gaps).astype(np.int64)
    return at[at < horizon_us]


def write_w1(world: World, out: Path, seed: int) -> dict:
    counts = {}
    for rate in RATES:
        rng = _rng(seed, f"w1-{rate}")
        at = poisson_schedule(rng, rate, RUN_US)
        qs = world.queries(rng, len(at))
        counts[f"w1-{rate:04d}"] = _write_lines(
            out / f"w1-{rate:04d}.tsv", (f"{t}\t{body(q | {'now': clock(int(t))})}" for t, q in zip(at, qs))
        )
    return counts


def write_correctness(world: World, out: Path, scale: str, seed: int) -> int:
    rng = _rng(seed, "correctness")
    n = CORRECTNESS[scale]
    qs = world.queries(rng, n)
    at = rng.integers(0, RUN_US, n)
    return _write_lines(
        out / "correctness.jsonl", (body({"id": i, "query": q | {"now": clock(int(t))}}) for i, (q, t) in enumerate(zip(qs, at)))
    )


def _events(directory: Path) -> tuple[pa.Table, np.ndarray]:
    ev = pq.read_table(directory / "stock_events.parquet")
    start_at = datetime.fromisoformat(json.loads((directory / "manifest.json").read_text())["events_start"])
    start = np.datetime64(start_at.astimezone(timezone.utc).replace(tzinfo=None), "ms")
    ts = ev["ts"].to_numpy().astype("datetime64[ms]")
    at = ((ts - start).astype(np.int64) * 1000 // COMPRESSION).astype(np.int64)  # µs after compression
    return ev, at


def write_w2_events(directory: Path, out: Path) -> int:
    ev, at = _events(directory)
    batch = at // BATCH_US
    rows = ev.to_pydict()
    ts = [t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z" for t in rows["ts"]]

    def lines():
        lo = 0
        while lo < len(batch):
            hi = int(np.searchsorted(batch, batch[lo], side="right"))
            evs = [
                {"ts": ts[i], "sku": rows["sku"][i], "location": rows["location"][i], "available": rows["available"][i]}
                for i in range(lo, hi)
            ]
            yield f"{(int(batch[lo]) + 1) * BATCH_US}\t{body({'events': evs})}"  # sent when the window closes
            lo = hi

    return _write_lines(out / "w2-events.tsv", lines())


def write_w2_probes(world: World, oracle: LocalOracle, out: Path, scale: str, seed: int) -> dict:
    """Events whose SKU's best tier changes at some destination, with nothing else happening to that SKU nearby."""
    rng = _rng(seed, "w2-probes")
    ev, at = _events(world.directory)
    sku = ev["sku"].to_numpy(zero_copy_only=False)
    loc = ev["location"].to_numpy(zero_copy_only=False)
    new = ev["available"].to_numpy()
    sent = (at // BATCH_US + 1) * BATCH_US

    by_sku = defaultdict(list)
    for i, s in enumerate(sku):
        by_sku[s].append(i)

    def previous(i: int) -> dict[str, int]:
        st = dict(oracle.initial_stock(sku[i]))
        for j in by_sku[sku[i]]:
            if j >= i:
                break
            st[loc[j]] = int(new[j])
        return st

    def quiet(i: int) -> bool:
        return all(j == i or abs(int(sent[j]) - int(sent[i])) > W2_QUIET_US for j in by_sku[sku[i]])

    window = np.flatnonzero((sent >= WARMUP_US) & (sent <= RUN_US - W2_QUIET_US))
    tried = kept = 0
    probes = []
    for i in rng.permutation(window):
        if len(probes) == W2_PROBES[scale]:
            break
        if not quiet(i):
            continue
        before = previous(i)
        after = before | {loc[i]: int(new[i])}
        if (before.get(loc[i], 0) > 0) == (int(new[i]) > 0):
            continue  # availability didn't flip: no answer can change
        tried += 1
        (code,) = world.postal_codes(rng, 1)
        now = clock(int(sent[i]))
        try:
            where = oracle.where(code)
        except LookupError:
            continue
        t = datetime.fromisoformat(now)
        b = oracle.promises(where, [sku[i]], t, stock={sku[i]: before})[sku[i]]
        a = oracle.promises(where, [sku[i]], t, stock={sku[i]: after})[sku[i]]
        if b.best_tier() == a.best_tier():
            continue
        found = world.where_is(sku[i], rng)
        if found is None:
            continue  # no search query holds this SKU
        c, pos = found
        query = {world.key: str(world.cat_ids[c]), "postal_code": code, "now": now, "sort": "relevance", "offset": pos // PAGE * PAGE, "limit": PAGE}
        probes.append(
            {"event": int(i), "sent_us": int(sent[i]), "query": query, "sku": sku[i], "before": item(sku[i], b), "after": item(sku[i], a)}
        )
        kept += 1
    probes.sort(key=lambda p: p["event"])
    n = _write_lines(out / "w2-probes.jsonl", (body(p) for p in probes))
    return {"w2-probes": n, "w2-probe-candidates-tried": tried}


def new_post_tables(directory: Path, seed: int) -> pa.Table:
    """Every price and every transit time of the W3 carrier changed."""
    rng = _rng(seed, "w3-tables")
    rr = pq.read_table(directory / "rate_rows.parquet")
    t = rr.filter(pc.equal(rr["service"], W3_SERVICE))
    price = t["price"].to_numpy()
    days = t["transit_days"].to_numpy()
    new_price = (np.round(price * rng.uniform(1.05, 1.30, len(price)) / 10) * 10).astype(np.int64)
    new_price = np.where(new_price == price, price + 10, new_price)
    step = np.where(rng.random(len(days)) < 0.5, -1, 1)
    new_days = np.where(days <= 1, days + 1, days + step).astype(np.int64)
    return t.set_column(t.schema.get_field_index("price"), "price", pa.array(new_price)).set_column(
        t.schema.get_field_index("transit_days"), "transit_days", pa.array(new_days)
    )


def write_w3(world: World, oracle: LocalOracle, out: Path, scale: str, seed: int) -> dict:
    new = new_post_tables(world.directory, seed)
    pq.write_table(new, out / f"w3-{W3_SERVICE}.parquet", compression="zstd")
    rng = _rng(seed, "w3-probes")
    now = clock(W3_SUBMIT_US)
    t = datetime.fromisoformat(now)
    probes, tried = [], 0
    while len(probes) < W3_PROBES[scale] and tried < 50 * W3_PROBES[scale]:
        tried += 1
        c = int(rng.choice(len(world.cat_ids), p=world.traffic))
        (code,) = world.postal_codes(rng, 1)
        skus = world.category_skus(c, PAGE)
        try:
            old_w: Where = oracle.where(code)
        except LookupError:
            continue
        new_w = oracle.where(code, replace={W3_SERVICE: new})
        before = [item(s, p) for s, p in oracle.promises(old_w, skus, t).items()]
        after = [item(s, p) for s, p in oracle.promises(new_w, skus, t).items()]
        if before != after:
            query = {world.key: str(world.cat_ids[c]), "postal_code": code, "now": now, "sort": "relevance", "offset": 0, "limit": PAGE}
            probes.append({"query": query, "before": before, "after": after})
    n = _write_lines(out / "w3-probes.jsonl", (body(p) for p in probes))
    return {"w3-rows": len(new), "w3-probes": n, "w3-probe-candidates-tried": tried}


def write_workloads(dataset: Path, raw_dir: Path, out: Path, search: bool = False) -> dict:
    """With `search`, every listing names a search query token drawn by traffic (Phase 6)."""
    t0 = time.perf_counter()
    manifest = json.loads((dataset / "manifest.json").read_text())
    scale, seed = manifest["scale"], manifest["seed"]
    out.mkdir(parents=True, exist_ok=True)
    world = World.load(dataset, raw_dir, search=search)
    oracle = LocalOracle(dataset)
    counts = write_w1(world, out, seed)
    counts["correctness"] = write_correctness(world, out, scale, seed)
    counts["w2-batches"] = write_w2_events(dataset, out)
    counts |= write_w2_probes(world, oracle, out, scale, seed)
    counts |= write_w3(world, oracle, out, scale, seed)
    doc = {
        "format": FORMAT_VERSION,
        "dataset": {"scale": scale, "seed": seed, "files": manifest["files"]},
        **({"listing": "search"} if search else {}),
        "day_start": DAY_START.isoformat(),
        "run_us": RUN_US,
        "warmup_us": WARMUP_US,
        "rates": list(RATES),
        "page": PAGE,
        "w2": {"compression": COMPRESSION, "batch_us": BATCH_US, "quiet_us": W2_QUIET_US},
        "w3": {"service": W3_SERVICE, "submit_us": W3_SUBMIT_US},
        "counts": counts,
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.iterdir()) if p.name != "manifest.json"},
    }
    (out / "manifest.json").write_text(json.dumps(doc, indent=2) + "\n")
    doc["seconds"] = round(time.perf_counter() - t0, 1)
    return doc
