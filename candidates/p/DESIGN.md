# P: eligible sets pushed to the search as bitmaps

Phase 6 candidate, gated ([search-protocol.md](../../docs/search-protocol.md), section 5). A search listing has two halves. The shop's search (the OpenSearch stand-in) owns which SKUs match the query and in what relevance order. P owns each SKU's delivery tier. P computes the tiers as Roaring bitmaps of SKU numbers and gives them to the search as filters, so the search returns the exact page, `total` and `tier_counts` in one call.

P is built from C-rust as frozen in Phase 5 ([DESIGN.md](../c-rust/DESIGN.md)) and on `lib/rust`. It keeps C-rust's structure: per query, a (location, weight class) → best tier table; per location, a bitmap of what is in stock; stock events under one write lock; rate table changes queued to one builder thread. It copies the parts it needs instead of changing the frozen candidate. It answers search listings only; a category listing is `bad_request`.

This page is written before the code, as #40 asks. The design is reviewed by André before tuning (#41).

**Design review: approved by André on 2026-12-17**, as described here (4 planes inline, cache keyed by the tier table), with the L outlook below known. Tuning (#41) works on the two L costs; if they don't come down enough, "passes M, fails L" is the result.

## What a query needs

For the query's zone, `now` and `methods`, every SKU in the catalog has a best tier from 0 to 10, or none. P keeps that as **E₀ … E₁₀**, the SKUs whose best tier is exactly t (disjoint sets of SKU numbers; `items.sku` is the row in `skus.parquet`).

The search doesn't get those 11 sets. It gets **4 bit planes**. Each SKU's tier becomes a code, 12 − t (2 to 12), and plane j holds the SKUs whose code has bit j set. One request to `items/_search`:

- `query`: a `function_score` over `term q = <token>`, with one function per non-empty plane (`terms` on `sku` with `value_type: bitmap`, weight 2ʲ), `score_mode: sum`, `boost_mode: replace`. A SKU's score is its tier's code. A SKU in no plane scores 1 (OpenSearch's value when no function matches), which is why the codes start at 2.
- `aggs`: a `terms` aggregation on the score (`script: _score`). Its buckets are the codes, and their counts are `tier_counts`. That doesn't depend on `max_tier`.
- `sort`: `_score` descending, then `rank` ascending, for `fastest`; `rank` ascending (with `track_scores`) for relevance.
- `post_filter`, only when the query filters (`max_tier` or `methods`): the union E₀ ∪ … ∪ E_max as one bitmap. `hits.total` is then `total`.
- `from`/`size` = `offset`/`limit`, `track_total_hits: true`, `_source: false`, `docvalue_fields: [sku]`.

The page's items (methods, dates, prices) are computed in P from its own stock and the slice, as in C-rust, for the SKUs the search returned.

**Why planes, not tier sets.** The protocol and the prototype speak of 11 cumulative sets (≤ 0, ≤ 1, …). The first version of P sent the 11 disjoint sets: one function each for the order and one `filters` bucket each for the counts. It was correct, but slow. OpenSearch checks every matching document against every bitmap in the request, and parses every bitmap first. The planes cut that from 11 bitmaps, twice, to 4 bitmaps, once. Measured below.

## Where the bitmaps live: inline, for now

Two options were open (#40):

| | Inline (in each request, base64) | Stored (a document in P's own index, by terms lookup) |
|---|---|---|
| Freshness | Always current: a stock event changes P's memory, and the next request carries it | Each change must be written to the search and refreshed: about 1 s, plus rewriting bitmaps of up to 1.6 MB each at L |
| Writes to the search | None | Every new cache entry before its first query (5 documents: 390 ms at L), and rewrites as stock changes: L has ~280 stock events per second, and one event can change the sets of every cached table |
| Memory added to the search | None | Every stored set, counted by the memory gate |
| Bytes per request | The planes and the filter's set: up to ~0.9 MB at M, ~8 MB at L | Ids only |

The measurements below say stored bitmaps are much cheaper for the search to read: at L, a query matching 10,000 SKUs took 14 ms with stored planes against 80 ms inline. But on M-7's correctness queries **86% of tier tables were cache misses** (each table a new entry). A stored set would have to be written before its first and often only query. So P sends the planes inline. The protocol keeps that choice open to tuning (#41).

## Computing the sets, and caching them

**Cache key.** The best tier of a SKU depends only on the (location, weight class) → best tier table of the query (C-rust's `tiers`: 50 × 18 cells at M, 500 × 18 at L, one byte each, with `methods` already applied). P keys its cache on that table itself (a hash, then a full compare). It doesn't key on (zone, start day, methods): two zones a day apart, or two `now` on the same side of every cutoff, often give the same table, and they share one entry. This also makes the key correct by construction: whatever enters a promise enters the table.

**A miss.** P runs the same scan C-rust runs on a category range, over the whole catalog. For each location that reaches the zone, and for each SKU number in its stock bitmap, it takes best[sku] = min(best[sku], tiers[location][class(sku)]). Then it builds E₀ … E₁₀ in one pass over `best`, and the planes from them. That is about 29 M bitmap entries at L and 2 M at M. Measured at M: 12 ms per miss.

**Size.** An entry is the 11 exact sets, the planes' base64 and the filter sets' base64, kept for reuse: about 1.4 MB at M. The cache is LRU under a byte budget (`--cache-gb`, 1 GB by default).

**Stock events.** Events change P's per-location stock bitmaps (in SKU numbers, under the write lock, as in C-rust), and append the SKU to a **change log**: a ring of (sequence, SKU). An entry remembers the sequence it is current to. On a hit, P catches the entry up before using it:

- for each SKU changed since then, recompute its best tier from its stock entries and the entry's table;
- move the SKU to its new set if the tier changed;
- if any moved, drop the planes' and filters' base64, which are rebuilt on the next use.

An entry that fell further behind than the ring holds is rebuilt. Work happens only for keys that are used, and a query never sees a set older than the events accepted before it. Freshness doesn't involve the search at all.

**Rate table changes.** As in C-rust, the builder thread builds the new view and swaps it. Weight classes and promises depend on the rates, so a swap drops the cache: the new view starts with an empty one. Propagation is measured as usual (gate 2 min at M, 10 min at L).

## The shortcut, and what it can skip

A query is answered without calling the search (`X-Search-Calls: 0`) when its answer doesn't depend on which SKUs match:

- **It filters** (`max_tier` or `methods`), and no SKU in the catalog has a tier (every Eₜ is empty). Then `total` is 0, `tier_counts` are all 0, and the page is empty. The common case is a `methods` filter that no location can serve at that postal code, such as same day outside the cities that have it. If only E₀ … E_max are empty, `total` and the page are still empty, but `tier_counts` ignores `max_tier` and needs the search. So that call asks for counts only (`size: 0`, no post filter).
- Without a filter, the listing still has every match, with no tier. That always needs the search, even if nothing is eligible. The protocol's wording ("if no SKU can qualify, it answers without calling the search") is right only for filtered queries, and that's how P applies it. When no set is non-empty, the request carries no bitmap.

An empty set is never sent, in either case.

## Deep pages

OpenSearch refuses `from + size` above 10,000 (`index.max_result_window`), and P may not change the `items` settings. W1 pages stop at page 20 (offset 912). But a W2 probe asks for the page its SKU is on in relevance order, and at L that can be offset 900,000.

For those pages, P finds the first SKU of the page by counting. It runs a binary search on `rank` with `_count` calls (the token, plus the filter if any): the smallest rank r with at least `offset + 1` matches at rank ≤ r. Then one search with `rank ≥ r`, `size = limit`. That's about log₂(N) ≈ 24 cheap calls at L. They are reported in `X-Search-Calls`, and they only weigh on freshness probes, not on W1. With `fastest`, P first picks the tier bucket the offset falls in (from `tier_counts`), then searches inside it the same way. That is correct but slow, and no workload asks for it.

## Unknown tokens

`unknown_query` is checked first, before the postal code, as in the oracle. P loads the list of tokens (the ids in `search_queries.parquet`, 2,000 strings) to know them. It never reads which SKUs a token matches (`search_terms.parquet`): that's the search's job (protocol, section 5).

## Consistency within one query

The sets for a request are taken under the stock read lock. The lock is released during the search call, because a call can take tens of ms and must not block stock events. The page's items are computed after the search returns. If a stock event lands on one of the page's SKUs during the call, its item can show a tier one event newer than the order and counts it was placed by. The correctness runs send no events, so they're unaffected. W2 probes only look at the probed SKU's item, which is then at least as fresh. C-rust didn't have this window, because it never released the lock mid-query.

## HTTP to the search

One `reqwest` client with a keep-alive pool, on the same tokio runtime. The search URL comes from `{search}` in `candidate.json`. Every response gets `X-Search-Calls`, `X-Search-Bytes` (request plus response bodies) and `X-Search-Micros` (time waiting on the search).

## Order of work

1. Search listings in `lib/rust`'s parser (`search` or `category`, exactly one), without changing what C-rust does with a category.
2. P with no cache (sets computed per query) and the request above: golden cases (`check --golden --search`) and correctness at S, then M and L against the expected answers.
3. Cache, change log and shortcut. Correctness again, then quick runs at M to measure hit rate, miss time, bytes and time in the search.
4. Deep pages, then a W2 check at L.
5. The levers above, only if the numbers ask for them, in #41.

## Measured so far

Apple M3 Pro, OpenSearch in Docker Desktop (heap 4 GB for M and for L-7, below the protocol's 8 GB at L, which doesn't fit the laptop's VM). Development numbers on seed 7, not results.

**Correctness.** Golden cases as search listings 32/32; S-7 500/500; M-7 5,000/5,000; L-7 2,000/2,000. Deep pages: the 15 deepest W2 probes of L-7 (offsets 568,752 to 835,152) found their SKU with the expected tier, in 25 or 26 calls and 0.6–0.8 s each.

**Where the search's time goes.** Single queries, median of 7, synthetic tier sets with the shape of the real ones (94% of SKUs eligible, 11 tiers of uneven size). Times are inside OpenSearch, seen from the client.

| Request | M, 72 k matches | L, 10 k matches | L, 100 k matches | L, 1 M matches |
|---|---:|---:|---:|---:|
| Token only (page and total) | 4.6 ms | 9.8 ms | 8.0 ms | 8.8 ms |
| 11 disjoint sets inline, counts by `filters` | 38 ms | – | – | – |
| 11 disjoint sets stored, counts by `filters` | 26 ms | – | 62 ms | 221 ms |
| 4 planes inline, `fastest` and counts | 25 ms | 80 ms | 88 ms | 240 ms |
| 4 planes stored, `fastest` and counts | – | 14 ms | 29 ms | 187 ms |
| One stored set as a filter, nothing else | – | – | 21 ms | 38 ms |

Two costs add up. The first is reading the bitmaps: about 13 ms per MB inline (11 sets on a token that matches nothing still took 17 ms at M), and much less when stored. The second is checking each matching document against each bitmap: about 25 ms per bitmap per million matches. Only fewer bitmaps or fewer matches reduce the second, and the 4 planes plus their counts are the least found so far.

**Quick run at M-7** (`run p M --quick --search`, one repetition, doesn't count):

| | |
|---|---:|
| p99 at 100 req/s (gate 50 ms) | 46.7 ms |
| p50 / p99 time in the search per query | 13.7 / 39.6 ms |
| p50 / p99 bytes to and from the search | 0.70 / 0.87 MB |
| Calls per query; shortcut share | 1; 0% |
| Freshness p99 / rate change propagation | 0.16 s / 2.1 s |
| Memory: P / added to the search | 1.51 GB / 0.06 GB |
| Cache on the correctness queries | 14% hits, 12 ms per miss |

At L-7, on the 2,000 correctness queries, the cache had **1% hits and 180 ms per miss** (about 14 MB per entry, so 1 GB holds 74).

M passes, with little room. **L fails as it stands, for two separate reasons**, each one over the gate (100 ms end to end) on its own:

1. **Misses.** Almost every query is a miss, and a miss scans 29 M stock entries: 180 ms.
2. **Broad queries in the search.** About 10% of queries match over 300,000 SKUs at L, so they set p99. One that matches 1 M takes ~190 ms in the search alone on this laptop with the best request found.

## After tuning (#41)

One change kept: a cache entry is one tier byte per SKU, built SKU by SKU from P's own list of where each SKU is in stock, split over 4 threads (`--build-threads`), with the planes filled in the same pass. A miss at L went from 180 ms to 26 ms (88 ms on one thread); at M from 13.5 to under 5 ms. Correct at M (5,000/5,000) and in the M quick run (golden, W2, W3).

It doesn't change the verdict. Every request carries the planes of the whole catalog (0.7 MB at M, 6.5 MB at L), and the search pays for reading them and checking every match against them. On the laptop, the W1 schedule at 100 req/s at M gives p99 59–90 ms, set by the time inside the search, and at L the search can't keep up even at 25 req/s. A cache can't fix that: an unbounded one would hit 53% at L. Storing the planes in the search, tried, cost more than it saved. Details in [tuning-log.md](../../docs/tuning-log.md).
