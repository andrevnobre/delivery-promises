# Tuning log

Protocol sections 3 and 10: each candidate gets one working session of tuning on seed 7, at M and L. Every optimization tried is logged here with numbers before and after, kept or not. At the end, each candidate's configuration is frozen at a recorded commit. Seed 42 is measured once after that, in Phase 5.

## Frozen configurations

Tuning ended on 2026-12-15. Every candidate is frozen at the commit that records this line in the log; the hash goes in #29. Seed 42 is measured with that commit, with `--final`.

## Before tuning: what touched seed 42

Seed 42 is for measurement only. During development (#21 to #27), seed 42 was used in these ways, listed so a reader can judge them:

- **Correctness checks.** The libraries and candidates were checked against the expected answers of S-42, M-42 and L-42 (every query equal), and against the W2 and W3 probes of S-42. These checks only say right or wrong, but they're still a look at the data.
- **One performance change was guided by seed 42 timings.** In `lib/go` (#22), the one-thread p99 over the L-42 correctness queries went from 92 ms to 26 ms after two changes: an atomic bitset instead of a lock per SKU, and a compact first pass. A profile on L-42 pointed at both. The same timings on L-7 would have pointed at the same code, but that wasn't checked first.
- **Quick runs** (development runs, never reported) of C-go, C-rust, A and B on S-42, and of C-go and B on M-42.
- **A partial full run of C-go on M-42** (golden, correctness, and W1 up to 200 req/s) was started by mistake as the "full M run completes" check of #24. It was stopped and its results deleted unread beyond the progress lines. The check runs on M-7 instead.

To keep this from happening again, the runner now defaults to seed 7, and refuses seed 42 without `--final` and in quick runs.

## C-go

Seed 7. "W1 direct" is the W1 schedule at 100 req/s for 70 s (10 s warm-up) against one candidate process, with the harness's load generator. "Bench" is one listing in a tight loop over the W1 queries (`go test -bench Listing`, `PROMISE_QUERIES=w1`). Quiet machine.

**Baseline** (commit 6a3317d), M-7:

- W1 direct: p50 1.67 ms, p99 4.94 ms.
- Bench: 152 µs and 58 KB per listing.
- The no-op candidate under the same load: p50 0.83 ms, p99 2.14 ms. That's the floor of HTTP plus the load generator.

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | **Hypothesis: GC causes the p99.** Checked with `GODEBUG=gctrace=1` during W1. | One GC every ~20 s, marking ~1 ms (M). At L: every 10–30 s, 1–6 ms. | Not a cause. Nothing changed |
| 2 | **Where the time goes under load.** Timed the handler inside the server. | Handler p50 0.85 ms, p99 3.3 ms under sparse load, vs 0.12 / 0.42 ms in a tight loop for the same queries. Sparse requests run on cold caches and maybe efficiency cores, so memory touched per query is what to cut. | Diagnosis |
| 3 | `lib/go`: holidays as a bitset per area instead of a map; the arrival cache as an immutable list per (location, service), read without a lock, instead of a map behind an RWMutex | Slice 66 → 30 µs; listing 152 → 115 µs; W1 direct p50 1.67 → 1.43 ms, p99 4.94 → 3.92 ms. Correct at S and M-7 | **Yes** |
| 4 | Scatter: intersect each location's bitmap with a precomputed range bitmap per category, then iterate in batches (`NextMany`) instead of `AdvanceIfNeeded` + `Next` | 115 → 115 µs; allocations 58 KB → 235 KB per listing | No |

At L-7 after #3:

- Bench (one thread, W1 queries): p50 0.83 ms, p99 5.5 ms.
- W1 direct: p50 3.6 ms, p99 15.4 ms (gate 100 ms).

## C-rust

Same method as C-go ("W1 direct": the W1 schedule at 100 req/s for 70 s, against one process).

**Baseline** (commit 290afd8):

- M-7: p50 1.56 ms, p99 4.4 ms.
- L-7: p50 4.17 ms, p99 19.3 ms, p99.9 65 ms.

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | `lib/rust`: the two `lib/go` changes. Holidays as a bitset per area instead of a `HashSet`. The arrival cache as a list per (location, service), each behind its own lock, instead of one `HashMap` behind one `RwLock` | M-7 p99 4.4 → 3.96 ms. L-7 p50 4.17 → 3.29 ms, p99 19.3 → 14.7 ms. Expected answers equal on M-7 (5000) and L-7 (2000) | **Yes** |

## A (S only, amendment 3)

**Baseline** (commit e293cbb), quick run on S-7, quiet machine: p99 199 ms already at 25 req/s; freshness p99 23.5 s; a rate change not visible within W3's 15 minutes; index 5.3 GB; golden 32/32, correctness 200/200.

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | B's page change (#5 there): the page scores only to sort by tier, total from the counts, index sorted by (`cat`, `rank`) | p99 at 25 req/s 199 → 164 ms. Freshness 23.5 → 27.8 s (one sample each, within noise). Golden 32/32, correctness 200/200 | **Yes** |

A's costs are in the documents: ~13,000 ranges per SKU, all rewritten by any stock event and rematerialized by any rate change. Nothing in a query can fix that, so the session stopped here.

## B

M-7 only: L needs a 12 GB heap, and Docker Desktop has 8.3 GB (open with André).

**Baseline** (commit 1f6a807). Quick run, quiet machine:

- p99 at 100 req/s: 144 ms (gate 50). At 25 req/s: 39 ms.
- Freshness p99: 9.9 s (gate 5).
- Propagation 3.3 s; memory 7.5 GB; correctness 200/200.

"Probe" is `TestProbeVariants`: the first 400 W1 queries, one at a time, straight to OpenSearch, timing the `_msearch` ("full" = counts + page).

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | **Where the time goes.** Probe of the parts. | Counts and page each cost about the same; the category filter alone is 1.3 ms. Both run in parallel inside `_msearch`, so the score query is the cost | Diagnosis |
| 2 | One search instead of two: aggregation over the category, page filter as `post_filter` | Probe full p50 8.9 → 7.8 ms, p99 equal. It saves CPU, not latency (the two searches run in parallel) | No: superseded by #5 |
| 3 | `cl` field, `<category>\|<location>`, instead of `terms` on `locs` (whose postings span the whole index) | Probe full p50 13.7 → 8.6 ms, p90 26 → 18 ms (same index, both fields) | **Yes** |
| 4 | **Profile API** on the slowest page search (a 20,000-document category): 70% of the time is `dis_max` advancing its sub-clauses. Clauses per query at M-7: 104. Grouped by (tier, service, location set), contiguous bands merged: 22 | Probe full p50 8.6 → 3.6 ms, p99 24 → 12 ms | **Yes** |
| 5 | Page without scores unless it sorts by tier; total from the counts (`track_total_hits: false` on the page); relevance + filter as a plain filter; index sorted by (`cat`, `rank`) | Measured together with #3 and #4 in the quick run below | **Yes** |

**After #3–#5**, quick run on M-7:

- p99 at 100 req/s: 144 → 16.5 ms. At 25 req/s: 39 → 27 ms.
- Freshness p99: 9.9 → 2.2 s.
- Propagation: 3.3 → 1.3 s.
- Golden 32/32; correctness 200/200, and 5000/5000 with `promise_harness check --workloads M-7`.

All M gates pass.

## P (Phase 6, #41)

Seed 7, laptop (Apple M3 Pro, OpenSearch in Docker Desktop, heap 4 GB). "Bench" is `p --bench-miss` on the first 60 correctness queries of L-7-search: the time to build one cache entry (every SKU's tier and the 4 planes, encoded), checked SKU by SKU against a plain reference.

**Baseline** (commit c46fc9d, design reviewed): M-7 quick run p99 46.7 ms at 100 req/s (gate 50). L-7: 1% cache hits on the correctness queries, 180 ms per miss; correctness took 295 ms per query, one at a time.

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | Build SKU by SKU instead of location by location, with the existing stock and 11 bitmaps, split over threads | Bench 169 → 195 ms on 1 thread; 58 ms on 4, 30 ms on 12 | No: superseded by #2 |
| 2 | Entry is one tier byte per SKU, not 11 bitmaps. P keeps its own CSR of the locations where each SKU is in stock (events move a SKU to an overlay). One pass per run of 65,536 SKUs fills the tiers and the 4 planes as bytes (`from_lsb0_bytes`). Option `--build-threads`, default 4 | Bench 180 → 88 ms on 1 thread, 46 on 2, 26 on 4, 19 on 8, 15 on 12. Planes 6.5 MB of base64 per entry at L | **Yes** |
| 3 | **Hit rate an LRU cache could get** (`p --bench-keys`), on the full W1 schedule at 100 req/s (36,013 queries) | L-7: 16,890 distinct tier tables. 100 entries: 5.6% hits; 1,000: 36.7%; unbounded: 53.1%. M-7: 14,436 distinct; 100: 11.8%; unbounded: 59.9% | Diagnosis |

**After #2**, quick run on M-7 (one repetition, 20 s measured per rate, so p99 rests on about 14 requests): golden 32/32, correctness 200/200, W2 and W3 without wrong answers. Misses 13.5 → 4.8 ms. p50 at 100 req/s 22.9 → 18.4 ms, but p99 46.7 → 63.3 ms. The p99 moved with the time inside the search (p99 39.6 → 52.6 ms, same bytes per query), not with P. More runs are needed before reading anything into it.
| 4 | **W1 direct on M-7** (the W1 schedule at 100 req/s for 70 s, 10 s warm-up, one P process), to get a p99 the quick run can't: `--build-threads` 4 and 1, alternated, three each | p99 4 threads: 90, 64, 59 ms; 1 thread: 253, 62, 54 ms (the first runs of each are on a cold search). p50 about 20 ms both. The time inside the search sets p99 in every run (search p99 54–85 ms, 46–224 ms); the build is under 5 ms a miss | Diagnosis. Default stays 4 |
| 5 | **Where the search's time goes**, queries one at a time (2,000 W1 queries, `X-Search-Micros` against the query's size) | Search p50 11.5 ms, p99 33 ms. Every query pays about 10 ms, even one that matches 10 SKUs: reading 0.6 MB of planes. The slowest 1% are relevance listings matching 70–100 k SKUs, 40–48 ms | Diagnosis |
| 6 | Relevance without `track_scores` (P computes the page's tiers itself) | Search p99 33.3 → 32.7 ms, the same | No |
| 7 | Planes stored in the search (index `p-planes`, one document per cache entry, stored on the entry's second use in the background, deleted 10 s after it's dropped), looked up by id when current. Alone it saves 7–8 ms per query (14.3 → 6.8 ms for 10 matches, 27 → 19 ms for 72 k). Correct: M-7 5,000/5,000 | W1 direct p99 145, 71, 64 ms against 90, 64, 59 without. Writing 0.7 MB per entry (1.3 GB on disk after a run, with merges) loads the search more than the hits save | No |
| 8 | **Codes chosen per entry** so the biggest tiers get one-bit codes (still decreasing with the tier, so `fastest` still sorts by score). Estimated on 8 M-7 entries from their tier shares (planes as bitsets or arrays, whichever is smaller) | 15–33% fewer bytes, so about 2–3 ms of the ~10 ms every query pays. Below the noise of p99 on this machine | Not built |
| 9 | **W1 direct on L-7** after #2 (search heap 4 GB, half the protocol's 8 GB, as the laptop's Docker VM can't hold more) | 100 req/s: 4,849 of 6,025 requests failed, search time p50 12.8 s. 25 req/s: 1,259 of 1,461 failed, search p50 11.2 s. OpenSearch's parent circuit breaker tripped 10,256 times: concurrent 6.5 MB requests don't fit a 4 GB heap. Cache 57 hits, 1,665 misses at 36 ms (4 threads, under load) | Diagnosis |

**End of P's tuning session** (2026-12-17). Kept: #2 (per-SKU tier entries, built in parallel, `--build-threads 4`). P is correct at M and L after it. On this laptop P doesn't pass M at 100 req/s (W1 direct p99 59–90 ms, set by the time inside the search) and can't run L under load at all. What sets both is the request's size: the 4 planes cover the whole catalog (0.7 MB at M, 6.5 MB at L), and the cache can't avoid that (an unbounded one would hit 53% at L; 1 GB holds about 60 L entries). The measurement that counts is #42's, on the AWS machine with the protocol's heap.

P is frozen at 46d73bd (2026-12-17); #42 measures that commit.

The seed 42 run of P (#42) at L stopped before W3 on a harness bug: the stand-in's reset got a 429 from a search still tripping its circuit breaker, and didn't retry. Fixed after the run (the harness retries a 429). Not repeated, with André's agreement: the verdict was already a fail at W1.

## H (Phase 7, #51)

Seed 7, laptop (Apple M3 Pro). "W1 direct" is the W1 schedule of `<scale>-7-geo` at one rate for 70 s (10 s warm-up), one candidate process, no other run; shape tests from the `X-Shape-Tests` header. X (the untuned reference, #50) is measured beside H for comparison.

**Baseline** (commit 077e285, resolution 9, design reviewed): M-7 quick run p99 0.85 ms at 100 req/s, every gate passed; correctness 5,000/5,000 at M-7; the index equal to the exact scan on 1 M points at M-7 and L-7 for resolutions 8, 9 and 10.

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | **Resolution, W1 direct on M-7** at 100 and 800 req/s: X, then H at 8, 9, 10 | p99 at 100 req/s: X 1.75 ms; H 1.77 / 1.77 / 1.77 ms. At 800: X 0.76; H 0.81 / 0.80 / 0.78 ms. Shape tests p99: X 8; H 4 / 2 / 1 | Diagnosis: no difference. The quick run's 0.85 against 1.81 ms was noise |
| 2 | **Resolution, W1 direct on L-7** at 100 and 400 req/s | p99 at 100: X 4.8 ms; H 5.0 / 5.2 / 5.1 ms. At 400: X 6.7 (p999 343 ms, once); H 4.7 / 4.7 / 4.7 ms. Shape tests p99: X 37 (max 54); H 18 / 7 / 3. Index: 23 k / 149 k / 1.0 M cells, built in 0.4 / 2 / 18 s (`--check-index`); with res 10, H was ready in 26 s | Diagnosis |
| 3 | X's p999 at L, 400 req/s, repeated twice, with H res 9 alternated | X p99 4.6, 4.4 ms, p999 6.2, 5.9 ms; H p99 4.7, 4.7 ms, p999 6.3, 6.3 ms | Diagnosis: the 343 ms was a one-off on the laptop |
| 4 | **Quick run on L-7**, res 9 (one repetition, events ×6) | Golden 51/51, correctness 200/200 (and 2,000/2,000 through `check`), p99 5.0 ms at 25 req/s and 5.2 ms at 100 (gate 100 ms), memory 2.2 GB (gate 16), freshness p99 0.11 s, area change lag p99 0.01 s (gate 10 s), propagation 3.3 s; ready in 10 s | Diagnosis |

**End of H's tuning session** (2026-12-17). Nothing changed: resolution stays 9. The cell index cuts exact shape tests per query (p99 at L: 37 for X, 7 for H at res 9), but those tests are a few microseconds against a listing of milliseconds, so latency, freshness and the area change lag are the same as X's within this laptop's noise. Res 10 would cut tests to 3 and cost 7 times the cells (1 M at L) and 18 s more at start; res 8 doubles tests for no gain either. The final run (#52) measures H and X as they are.

H is frozen at the commit that adds this entry (2026-12-17); #52 measures that commit.
