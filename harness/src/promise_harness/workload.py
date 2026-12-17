"""#16: workload files, generated once per (scale, seed) and shared by every candidate.

Protocol section 4; layout and file formats in docs/workloads.md.

    w1-0025.tsv .. w1-0800.tsv   W1: one open-loop schedule per offered rate (send time, body)
    correctness.jsonl            sampled W1 queries for the correctness check
    w2-events.tsv                W2: stock event batches, time-compressed ×10
    w2-probes.jsonl              W2: probe queries whose answer an event changes
    w3-post.parquet              W3: replacement tables for the post carrier
    w3-probes.jsonl              W3: queries whose page the new tables change
    manifest.json                parameters, counts and SHA-256 of every file

With `geo` (Phase 7, docs/geo-protocol.md section 5) every query carries a buyer point from
the dataset's pool, W2's events include the dark stores', and two more things are written:

    w2-area-events.tsv           W2: area event batches, time-compressed ×10, for POST /area-events
    (w2-probes.jsonl)            also holds area probes, marked "kind": "area"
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
from promise_ref.drawn import Point, Polygon, contains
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
W2_AREA_PROBES = {"S": 20, "M": 100, "L": 100}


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
    points: pa.Table | None = None  # Phase 7: the buyer point pool (postal_code, lat, lng)

    @classmethod
    def load(cls, directory: Path, raw_dir: Path, search: bool = False, geo: bool = False) -> World:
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
            pq.read_table(directory / "geo_points.parquet", columns=["postal_code", "lat", "lng"]) if geo else None,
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

    def destinations(self, rng: np.random.Generator, n: int) -> list[tuple[str, dict | None]]:
        """(postal code, point or None). With the point pool (Phase 7), a uniform draw from it:
        the pool is already drawn by population, with code and point in one municipality."""
        if self.points is None:
            return [(c, None) for c in self.postal_codes(rng, n)]
        i = rng.integers(0, len(self.points), n)
        codes = self.points["postal_code"].take(pa.array(i)).to_pylist()
        lat = self.points["lat"].to_numpy()[i]
        lng = self.points["lng"].to_numpy()[i]
        return [(c, {"lat": int(a), "lng": int(b)}) for c, a, b in zip(codes, lat, lng)]

    def queries(self, rng: np.random.Generator, n: int) -> list[dict]:
        """n W1 queries without `now`: category, postal code (and point), filters, sort, page (protocol section 4)."""
        cats = rng.choice(len(self.cat_ids), size=n, p=self.traffic)
        dests = self.destinations(rng, n)
        f = rng.random(n)
        tiers = rng.integers(0, 3, n)
        fastest = rng.random(n) < 0.15
        p = rng.random(n)
        pages = np.where(p < 0.80, 1, np.where(p < 0.95, rng.integers(2, 6, n), rng.integers(6, 21, n)))
        out = []
        for i in range(n):
            q = {self.key: str(self.cat_ids[cats[i]]), "postal_code": dests[i][0]}
            if dests[i][1] is not None:
                q["point"] = dests[i][1]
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


def _start(directory: Path) -> np.datetime64:
    start_at = datetime.fromisoformat(json.loads((directory / "manifest.json").read_text())["events_start"])
    return np.datetime64(start_at.astimezone(timezone.utc).replace(tzinfo=None), "ms")


def _events(directory: Path, geo: bool = False) -> tuple[pa.Table, np.ndarray]:
    """Stock events in time order (with `geo`, the dark stores' merged in, stably by time)
    and their send offsets in µs after compression."""
    ev = pq.read_table(directory / "stock_events.parquet")
    if geo:
        ev = pa.concat_tables([ev, pq.read_table(directory / "geo_stock_events.parquet").cast(ev.schema)])
        ev = ev.take(pa.array(np.argsort(ev["ts"].to_numpy().astype("datetime64[ms]"), kind="stable")))
    start_at = datetime.fromisoformat(json.loads((directory / "manifest.json").read_text())["events_start"])
    start = np.datetime64(start_at.astimezone(timezone.utc).replace(tzinfo=None), "ms")
    ts = ev["ts"].to_numpy().astype("datetime64[ms]")
    at = ((ts - start).astype(np.int64) * 1000 // COMPRESSION).astype(np.int64)  # µs after compression
    return ev, at


def write_w2_events(directory: Path, out: Path, geo: bool = False) -> int:
    ev, at = _events(directory, geo)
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


def write_w2_probes(world: World, oracle: LocalOracle, out: Path, scale: str, seed: int, geo: bool = False) -> dict:
    """Events whose SKU's best tier changes at some destination, with nothing else happening to that SKU nearby."""
    rng = _rng(seed, "w2-probes")
    ev, at = _events(world.directory, geo)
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
        ((code, pt),) = world.destinations(rng, 1)
        now = clock(int(sent[i]))
        try:
            where = oracle.where(code)
        except LookupError:
            continue
        t = datetime.fromisoformat(now)
        point = Point(pt["lat"], pt["lng"]) if pt else None
        areas = area_state_at(world.directory, int(sent[i])) if geo else None
        b = oracle.promises(where, [sku[i]], t, stock={sku[i]: before}, point=point, areas=areas)[sku[i]]
        a = oracle.promises(where, [sku[i]], t, stock={sku[i]: after}, point=point, areas=areas)[sku[i]]
        if b.best_tier() == a.best_tier():
            continue
        found = world.where_is(sku[i], rng)
        if found is None:
            continue  # no search query holds this SKU
        c, pos = found
        query = {world.key: str(world.cat_ids[c]), "postal_code": code} | ({"point": pt} if pt else {})
        query |= {"now": now, "sort": "relevance", "offset": pos // PAGE * PAGE, "limit": PAGE}
        probes.append(
            {"event": int(i), "sent_us": int(sent[i]), "query": query, "sku": sku[i], "before": item(sku[i], b), "after": item(sku[i], a)}
        )
        kept += 1
    probes.sort(key=lambda p: p["event"])
    counts = {"w2-probe-candidates-tried": tried}
    if geo:
        area_probes, counts["w2-area-probe-candidates-tried"] = make_area_probes(world, oracle, scale, seed, ev, sent)
        counts["w2-area-probes"] = len(area_probes)
        probes += area_probes
        # One list in send order: the runner starts probes in file order on a bounded pool,
        # so a probe listed after many earlier ones would start late and see a later state.
        probes.sort(key=lambda p: (p["sent_us"], p.get("kind", "stock"), p["event"]))
    counts["w2-probes"] = _write_lines(out / "w2-probes.jsonl", (body(p) for p in probes))
    return counts


# -- Phase 7: area events ------------------------------------------------------------


def _area_events(directory: Path) -> tuple[list[dict], np.ndarray]:
    """Area events in time order and their send times in µs (the end of their 100 ms batch)."""
    rows = pq.read_table(directory / "geo_area_events.parquet").to_pylist()
    start = _start(directory)
    ts = np.array([r["ts"].replace(tzinfo=None) for r in rows], dtype="datetime64[ms]")
    at = ((ts - start).astype(np.int64) * 1000 // COMPRESSION).astype(np.int64)
    return rows, (at // BATCH_US + 1) * BATCH_US


def area_state_at(directory: Path, sent_us: int) -> dict[str, Polygon]:
    """Every area's polygon once all area batches sent before `sent_us` are applied (the initial
    shape for areas no event touched)."""
    rows, sent = _area_events(directory)
    out = {}
    for r, s in zip(rows, sent):
        if s >= sent_us:
            break
        out[r["area"]] = Polygon(tuple(r["lat"]), tuple(r["lng"]))
    return out


def write_w2_area_events(directory: Path, out: Path) -> int:
    rows, sent = _area_events(directory)

    def lines():
        lo = 0
        while lo < len(rows):
            hi = int(np.searchsorted(sent, sent[lo], side="right"))
            evs = [
                {"ts": rows[i]["ts"].strftime("%Y-%m-%dT%H:%M:%S.") + f"{rows[i]['ts'].microsecond // 1000:03d}Z",
                 "area": rows[i]["area"], "lat": rows[i]["lat"], "lng": rows[i]["lng"]}
                for i in range(lo, hi)
            ]
            yield f"{int(sent[lo])}\t{body({'events': evs})}"
            lo = hi

    return _write_lines(out / "w2-area-events.tsv", lines())


def make_area_probes(world: World, oracle: LocalOracle, scale: str, seed: int, ev: pa.Table, ev_sent: np.ndarray) -> tuple[list[dict], int]:
    """Area events that move a point in or out of a store's area so that a SKU stocked there
    enters or leaves `max_tier = 0` at that point. Quiet: no other area event within ±30 s
    on an area whose bounding box holds the point, and no stock event for the SKU within ±30 s.
    The point's postal code is drawn in the store's municipality."""
    rng = _rng(seed, "w2-area-probes")
    rows, sent = _area_events(world.directory)
    polys = [Polygon(tuple(r["lat"]), tuple(r["lng"])) for r in rows]
    origin_of = {}
    for r in pq.read_table(world.directory / "geo_rate_rows.parquet", columns=["origin", "area"]).to_pylist():
        origin_of[r["area"]] = r["origin"]
    geo_stock = pq.read_table(world.directory / "geo_stock.parquet", columns=["sku", "location"])
    stocked: dict[str, list[str]] = defaultdict(list)
    for s, l in zip(geo_stock["sku"].to_pylist(), geo_stock["location"].to_pylist()):
        stocked[l].append(s)
    areas = pq.read_table(world.directory / "geo_areas.parquet").to_pylist()
    shape = {a["id"]: Polygon(tuple(a["lat"]), tuple(a["lng"])) for a in areas}
    ev_sku = ev["sku"].to_numpy(zero_copy_only=False)
    ev_loc = ev["location"].to_numpy(zero_copy_only=False)
    ev_new = ev["available"].to_numpy()
    by_sku: dict[str, list[int]] = defaultdict(list)
    for j, s in enumerate(ev_sku):
        by_sku[s].append(j)
    ranges = {}
    rr = pq.read_table(world.directory / "area_ranges.parquet").to_pylist()
    for r in rr:
        ranges.setdefault(r["area"], []).append((r["key_start"], r["key_end"]))

    probes, tried = [], 0
    window = np.flatnonzero((sent >= WARMUP_US) & (sent <= RUN_US - W2_QUIET_US))
    for i in rng.permutation(window):
        if len(probes) == W2_AREA_PROBES[scale]:
            break
        a = rows[i]["area"]
        state = {r["area"]: p for r, p, s in zip(rows, polys, sent) if s < sent[i]}
        old = state.get(a, shape[a])
        new = polys[i]
        box = (min(old.bbox()[0], new.bbox()[0]), max(old.bbox()[1], new.bbox()[1]),
               min(old.bbox()[2], new.bbox()[2]), max(old.bbox()[3], new.bbox()[3]))
        pt = None
        for _ in range(200):
            p = Point(int(rng.integers(box[0], box[1] + 1)), int(rng.integers(box[2], box[3] + 1)))
            if contains(old, p) != contains(new, p):
                pt = p
                break
        if pt is None:
            continue
        def near(j: int) -> bool:
            b = (state.get(rows[j]["area"]) or shape[rows[j]["area"]]).bbox()
            return b[0] <= pt.lat <= b[1] and b[2] <= pt.lng <= b[3]
        if any(j != i and abs(int(sent[j]) - int(sent[i])) <= W2_QUIET_US and near(j) for j in range(len(rows))):
            continue
        store = origin_of[a]
        muni = oracle.locations[store].area
        s, e = ranges[muni][int(rng.integers(len(ranges[muni])))]
        code = f"{int(rng.integers(s, e + 1)):08d}"
        now = clock(int(sent[i]))
        t = datetime.fromisoformat(now)
        where = oracle.where(code)
        for sku in rng.choice(stocked[store], size=min(20, len(stocked[store])), replace=False):
            tried += 1
            js = by_sku.get(sku, [])
            if any(abs(int(ev_sent[j]) - int(sent[i])) <= W2_QUIET_US for j in js):
                continue
            st = dict(oracle.initial_stock(sku))
            for j in js:
                if ev_sent[j] >= sent[i]:
                    break
                st[ev_loc[j]] = int(ev_new[j])
            b = oracle.promises(where, [sku], t, stock={sku: st}, point=pt, areas=state)[sku]
            after = state | {a: new}
            af = oracle.promises(where, [sku], t, stock={sku: st}, point=pt, areas=after)[sku]
            if (b.best_tier() == 0) == (af.best_tier() == 0):
                continue
            found = world.where_is(str(sku), rng)
            if found is None:
                continue
            c, pos = found
            query = {world.key: str(world.cat_ids[c]), "postal_code": code, "point": {"lat": pt.lat, "lng": pt.lng},
                     "now": now, "sort": "relevance", "offset": pos // PAGE * PAGE, "limit": PAGE}
            probes.append({"kind": "area", "event": int(i), "sent_us": int(sent[i]), "query": query, "sku": str(sku),
                           "before": item(str(sku), b), "after": item(str(sku), af)})
            break
    probes.sort(key=lambda p: p["event"])
    return probes, tried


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


def write_w3(world: World, oracle: LocalOracle, out: Path, scale: str, seed: int, geo: bool = False) -> dict:
    new = new_post_tables(world.directory, seed)
    pq.write_table(new, out / f"w3-{W3_SERVICE}.parquet", compression="zstd")
    rng = _rng(seed, "w3-probes")
    now = clock(W3_SUBMIT_US)
    t = datetime.fromisoformat(now)
    probes, tried = [], 0
    while len(probes) < W3_PROBES[scale] and tried < 50 * W3_PROBES[scale]:
        tried += 1
        c = int(rng.choice(len(world.cat_ids), p=world.traffic))
        ((code, pt),) = world.destinations(rng, 1)
        skus = world.category_skus(c, PAGE)
        try:
            old_w: Where = oracle.where(code)
        except LookupError:
            continue
        new_w = oracle.where(code, replace={W3_SERVICE: new})
        point = Point(pt["lat"], pt["lng"]) if pt else None
        areas = None  # W3 sends no area events: the candidate keeps the initial shapes
        before = [item(s, p) for s, p in oracle.promises(old_w, skus, t, point=point, areas=areas).items()]
        after = [item(s, p) for s, p in oracle.promises(new_w, skus, t, point=point, areas=areas).items()]
        if before != after:
            query = {world.key: str(world.cat_ids[c]), "postal_code": code} | ({"point": pt} if pt else {})
            query |= {"now": now, "sort": "relevance", "offset": 0, "limit": PAGE}
            probes.append({"query": query, "before": before, "after": after})
    n = _write_lines(out / "w3-probes.jsonl", (body(p) for p in probes))
    return {"w3-rows": len(new), "w3-probes": n, "w3-probe-candidates-tried": tried}


def write_workloads(dataset: Path, raw_dir: Path, out: Path, search: bool = False, geo: bool = False) -> dict:
    """With `search`, every listing names a search query token drawn by traffic (Phase 6).
    With `geo`, every listing carries a buyer point and W2 adds area events (Phase 7)."""
    t0 = time.perf_counter()
    manifest = json.loads((dataset / "manifest.json").read_text())
    scale, seed = manifest["scale"], manifest["seed"]
    out.mkdir(parents=True, exist_ok=True)
    world = World.load(dataset, raw_dir, search=search, geo=geo)
    oracle = LocalOracle(dataset, geo=geo)
    counts = write_w1(world, out, seed)
    counts["correctness"] = write_correctness(world, out, scale, seed)
    counts["w2-batches"] = write_w2_events(dataset, out, geo)
    if geo:
        counts["w2-area-batches"] = write_w2_area_events(dataset, out)
    counts |= write_w2_probes(world, oracle, out, scale, seed, geo)
    counts |= write_w3(world, oracle, out, scale, seed, geo)
    doc = {
        "format": FORMAT_VERSION,
        "dataset": {"scale": scale, "seed": seed, "files": manifest["files"]},
        **({"listing": "search"} if search else {}),
        **({"geo": True} if geo else {}),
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
