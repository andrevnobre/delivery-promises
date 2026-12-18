# Results

The final measurement, on the held-out seed 42, under the frozen protocol ([benchmark-protocol.md](benchmark-protocol.md)).

**Setup**
- Machine: an AWS `m7g.4xlarge` (16 Graviton3 cores, 64 GB, Ubuntu 24.04, Docker), as set by amendment 4.
- Code: every run used commit `f6bba5e` with a clean tree. The candidates were frozen at `3bd8464` after tuning on seed 7 ([tuning-log.md](tuning-log.md)).
  - *Note:* the raw `env.json` files record the commit as `f18a765`. On 2026-12-16 the history was rewritten to drop a test binary committed by mistake. That changed every commit id but no file. `f18a765` is now `f6bba5e`, and the file tree is identical (`45325bd`).
- Timing: 9 runs, one after another, from 2026-12-15 17:27 to 2026-12-16 11:04 UTC.
- Raw results: `results/<candidate>/<scale>-42/<time>/`.
- Generated table: [results/SUMMARY.md](../results/SUMMARY.md).

## Winner

**C-rust**, the bitmap sidecar written in Rust.

The protocol's decision rule (section 8) is applied at L. Two candidates pass there: C-go and C-rust. Both hold the highest offered rate, 800 req/s, so they are within 10% of each other. Lower steady-state memory then decides: **C-rust uses 1.66 GB and C-go uses 3.21 GB.**

## Gates

| Candidate | Data | Verdict | Throughput | p99 @ 100 req/s | Memory | Freshness p99 | Propagation | Correctness |
|---|---|---|---:|---:|---:|---:|---:|---|
| C-rust | M-42 | **pass** | 800 req/s | 0.59 ms | 0.20 GB | 0.00 s | 0.76 s | pass |
| C-go | M-42 | **pass** | 800 req/s | 0.85 ms | 0.36 GB | 0.00 s | 1.66 s | pass |
| B | M-42 | **fail** (memory) | 800 req/s | 18.75 ms | **8.01 GB** | 1.67 s | 1.85 s | pass |
| C-rust | L-42 | **pass** | 800 req/s | 5.47 ms | 1.66 GB | 0.01 s | 4.89 s | pass |
| C-go | L-42 | **pass** | 800 req/s | 8.49 ms | 3.21 GB | 0.02 s | 14.05 s | pass |
| B | L-42 | **fail** (latency, memory) | 0 | 216.57 ms at 25 req/s | **17.01 GB** | 7.23 s | 15.32 s | pass |
| A | S-42 | **fail** (latency, freshness, propagation) | 0 | 289.54 ms at 25 req/s | 4.20 GB | 12.66 s | 338.25 s | 53 wrong answers during W3 |

**Limits:**
- M: p99 ≤ 50 ms, memory ≤ 8 GB, freshness ≤ 5 s, propagation ≤ 120 s.
- L: p99 ≤ 100 ms, memory ≤ 16 GB, freshness ≤ 10 s, propagation ≤ 600 s.
- A was built at S only (amendment 3). It is held to the M limits.

**How to read the table:**
- Throughput is the highest rate where the median p99 stays within the limit with no errors.
- Memory is the steady state during W1, with every process summed, Docker included.
- When a candidate failed at the first rate, its p99 is shown at that rate, 25 req/s.

**Load generator calibration.** The no-op target measures the harness's own cost. Its p99 is 0.14–0.20 ms at every rate up to 800 req/s, at both M and L. So the generator adds under 0.2 ms to any number above.

## Latency by offered rate, L-42 (median of 3 repetitions, p99 ms)

| req/s | 25 | 50 | 100 | 200 | 400 | 800 |
|---|---:|---:|---:|---:|---:|---:|
| C-rust | 5.18 | 5.18 | 5.47 | 6.03 | 6.44 | 6.46 |
| C-go | 8.62 | 8.49 | 8.49 | 8.44 | 8.39 | 8.36 |
| B | 216.57 | – | – | – | – | – |

800 req/s is the top of the protocol's ladder. Neither C candidate reached its limit, so their real ceiling is higher than what was measured.

## Cold build (W4)

| Candidate | Data | First correct answer | Peak memory | Index on disk |
|---|---|---:|---:|---:|
| C-rust | M-42 | 1.04 s | 0.14 GB | – |
| C-go | M-42 | 3.86 s | 0.31 GB | – |
| B | M-42 | 32.51 s | 7.64 GB | 0.40 GB |
| C-rust | L-42 | 10.56 s | 1.65 GB | – |
| C-go | L-42 | 39.73 s | 3.09 GB | – |
| B | L-42 | 167.23 s | 17.22 GB | 1.97 GB |
| A | S-42 | 95.84 s | 4.24 GB | 4.44 GB |

## What the numbers say

**The core idea holds.** The idea was to split the answer into three parts that change at different speeds:
- stock per location, which changes every minute;
- a small table of (location, zone, weight class) → tier, which changes when the rate tables change;
- the catalog.

Both candidates built this way pass every gate at L with a large margin.

**C-rust vs C-go.** Both use the same design. Rust is faster at L (p99 5.5 vs 8.5 ms) and uses about half the memory (1.66 vs 3.21 GB). It also rebuilds after a rate change 3 times faster (4.9 vs 14.1 s). In both, stock events show up almost at once: freshness is under 0.02 s, because a stock event only flips a bit.

**B, OpenSearch with the expansion at query time.** B gives correct answers at every scale, and at M it is fast enough (p99 18.75 ms). What fails is memory:
- At M it uses 8.01 GB against an 8 GB limit, a miss of 10 MB. On the laptop's seed-7 run it used 7.46 GB.
- At L, the 12 GB heap plus the operating system reach 17 GB.
- Also at L, the queries grow with the number of locations and slow down: p99 reaches 217 ms at only 25 req/s.

The result stands as measured; nothing was retuned after seed 42. Changing the heap size would be a new configuration, which the protocol does not allow after the freeze.

**A, OpenSearch with the expansion at index time.** A stores ranges per (time slot, method, tier) on every SKU. It was built only at S, as decided in amendment 3, and fails there:
- The index is larger than the catalog it serves: 4.4 GB at S.
- A query is slow even at 25 req/s, with p99 290 ms.
- A stock event takes 12.7 s to show at p99.
- A rate change forces every slot to be materialized again. That took about 5.5 minutes. During the rebuild, W1's p99 rose to 15 s, and 53 answers matched neither the old nor the new state. In every one of them, a promise came back empty where one was expected.

This is the "precompute everything" cost that the project set out to avoid. It shows up even at the smallest scale.

## Caveats

- This is one machine, with the load generator on the same host, pinned to 2 cores. The numbers compare the candidates with each other; they are not capacity figures for production.
- Everything here uses synthetic data ([data-card.md](data-card.md)).
- Before the freeze, seed 42 was used by mistake for a few quick runs on the laptop. They are disclosed in [tuning-log.md](tuning-log.md). No tuning decision came from them.
- Claude wrote every candidate. Protocol section 10 describes how uneven effort was limited, and [tuning-log.md](tuning-log.md) lists every optimization tried.

## Phase 4: the statistical promise

Rules in [accuracy-protocol.md](accuracy-protocol.md), frozen before any estimator was fitted. Build and tuning in [statistical-promise.md](statistical-promise.md). The configurations were chosen on seed 7, refitted on January–April of seed 42, and evaluated **once** on the May holdout (`uv run python -m promise_stats evaluate M|L --final --ceiling`, at 9a48511). Raw output: `results/statistical/`.

### Winner: H, back-off by route

H passes at M and L and has the shortest mean promise at L. S passes too, 0.03 days longer, and inside the 0.05-day tie the simpler estimator wins anyway. G passes, but promises 1.8 days more.

| L-42, May | On time | Promise (days) | Worst group | Passes |
|---|---:|---:|---|---|
| T, the rate table | 70.3% | 7.22 | 46.7% (express/MG) | no |
| G, one quantile per service (*q* 0.9125) | 97.0% | 9.87 | 91.8% (sameday/RJ) | yes |
| **H, back-off** (*q* 0.85, *n_min* 20) | **91.1%** | **8.09** | 87.6% (express/AC) | **yes** |
| S, shrinkage (*q* 0.8375, *k* 30) | 91.3% | 8.12 | 86.6% (sameday/RJ) | yes |
| Ceiling: knows the truth (*q* 0.85), report only | 91.4% | 8.09 | 89.1% (heavy/TO) | – |

| M-42, May | On time | Promise (days) | Worst group | Passes |
|---|---:|---:|---|---|
| T | 71.0% | 6.94 | 39.5% (heavy/RJ) | no |
| G | 96.8% | 9.57 | 87.0% (nextday/RJ) | yes |
| H | 91.3% | 7.83 | 87.3% (heavy/TO) | yes |
| S | 91.0% | 7.79 | 87.3% (express/DF) | yes |
| Ceiling | 91.6% | 7.85 | 88.1% (northeast/RN) | – |

H by fitting shipments per route (service, origin, municipality), L-42: 0 shipments, 90.9% on time; 1–9, 91.3%; 10 or more, 90.9%.

### Listing effect, M-42

The oracle answered the benchmark's correctness queries on the deterministic dataset and on `M-42-stat-H` (H fitted on January–April). Over the 3,218 queries with no filter, covering 11.2 M deliverable (SKU, query) pairs:

| | Table | Statistical (H) |
|---|---:|---:|
| Deliverable SKUs shown "up to 2 days" | 27.2% | 23.2% |

- 14.6% of the SKUs that were "up to 2 days" leave that filter.
- On the first pages (127,672 SKUs found in both answers), 34% change tier: 31% get slower and 3% faster.

Speed is unchanged. C-rust and C-go load the statistical dataset with no code change. On M-7-stat-H they match the oracle on 5,000 of 5,000 queries, with the same latency as on the table (#34).

### What the numbers say

- **The table's promise is kept 70% of the time.** Learning about 0.9 days of offset per route lifts it to 91%, with a mean promise of 8.1 days against 7.2.
- **Lateness is a property of routes, not of services.** One quantile per service has to promise 2.6 more days than the table to get its worst group over 80%.
- **Back-off reaches the ceiling.** H equals the estimator that knows how the history was made (8.09 days at L). The bias was generated per (service, origin, state), and that level has enough shipments. So routes with no history do as well as dense ones. Shrinkage adds nothing on this data.
- **The 1-point margin set on seed 7 was needed.** Every estimator landed between 91.0% and 91.4% on the holdout. Aiming at exactly 90% would have left some of them a step below it.

### Caveats

- The history is synthetic and has no seasonality, weight or weekday effects. Its route effects live at one level, the state. On real data the winner of H against S could change.
- The ceiling knows only the probability of the "remote town" extra, not which towns got it, so it isn't a hard bound.

## Phase 6: search with a delivery filter

Rules in [search-protocol.md](search-protocol.md), frozen before building. P pushes each query's delivery tiers into the shop's search as 4 Roaring bit planes over the catalog, so the search returns the exact page, `total` and `tier_counts` in one call ([candidates/p/DESIGN.md](../candidates/p/DESIGN.md)). Tuned on seed 7 ([tuning-log.md](tuning-log.md)), frozen at 46d73bd, measured once on seed 42 on the AWS m7g.4xlarge with the protocol's search heap (4 GB at M, 8 GB at L). Raw output: `results/p/` and `results/w/`.

| Seed 42 | P at M-42 | P at L-42 | W at M-42 |
|---|---:|---:|---:|
| Verdict | **pass** | **fail** | **fail** |
| Golden; correctness | 32/32; 5,000/5,000 | 32/32; 2,000/2,000 | 32/32; 5,000/5,000 |
| p99 at 100 req/s (gate 50 ms at M, 100 ms at L) | 44.6 ms | not reached: 385–432 ms and thousands of errors at 25 req/s | not reached: 3.07 s at 25 req/s |
| Highest rate within the gate | 200 req/s | none | none |
| Search calls per query, p50 / p99 | 1 / 1 | 1 / 1 | 1 / 87 (max 100) |
| Time in the search per query, p50 / p99 (100 req/s at M, 25 at L and for W) | 9 / 40 ms | 64 ms p50 | 22 ms / 2.9 s |
| Bytes to and from the search per query | 0.70 MB | 6.7 MB | 0.76 MB mean, 7.7 MB p99 |
| Steady-state memory (candidate plus what it adds to the search) | 3.86 GB | – | – (no rate passed; 0.25 GB at 25 req/s, search +0.18 GB) |
| Freshness p99 | 0.15 s | 4.7–25 s, with failed answers | 89.8 s |
| Rate change propagation | 1.26 s | not run | 147.9 s |
| Cold start to first correct answer | 0.95 s | – | 0.96 s |

The L run is partial: it stopped before W3 on a harness bug, now fixed, and was not repeated ([PARTIAL.md](../results/p/L-42-search/20261217T131811Z/PARTIAL.md)).

### What the numbers say

- **At 1M SKUs, pushing the eligible set into the search works.** P passes every gate at M with room (p99 44.6 ms up to 200 req/s), and every answer is exact, deep pages included.
- **At 10M SKUs it fails, and the reason is the request's size.** The planes cover the whole catalog, whatever the query matches: 6.7 MB per request at L. OpenSearch spends tens of ms reading them, and concurrent requests fill an 8 GB heap until its circuit breaker refuses them. The cost grows with the catalog, not with the result.
- **A cache doesn't save it.** Replaying W1 at L, even an unbounded cache of tier sets would hit 53% of the time; one that fits in 1 GB hits about 3%. Storing the planes in the search was tried in tuning and cost more than it saved.
- **The plain loop is far worse at the same scale.** W (#43) reads the token's matches from the search in windows of 1,000 and applies the promise itself. Every answer is exact, but a broad token takes up to 100 calls and seconds; at 25 req/s its p99 is 3.07 s, 60 times the gate, and the backlog pushes freshness to 90 s and rate propagation past 120 s. P at M is what you get by not making those round trips.
- **What could change the verdict** is a request that grows with the matches instead of the catalog, for example planes only over each query's matches. That is a different candidate and was not built.

### Caveats

- The search is a stand-in: synthetic query tokens, one shard, no text scoring. A real search does more work per query, which makes P's share smaller but the time budget tighter.
- W was measured only at M. At L it would only be slower: more matches per token means more windows.
- W's W2 and W3 numbers mostly measure its backlog under W1 load: probes queue behind slow queries. Its event handling is the same as C-rust's, so they say little about how fresh W's data is.


## Phase 7: drawn delivery areas

Rules in [geo-protocol.md](geo-protocol.md), frozen before building. Dark stores draw their own delivery areas (two rings each, some hand-drawn), and a listing query carries a point beside the postal code. H keys zones by H3 cell beside postal zones and runs the exact shape test only in cells an edge crosses ([candidates/h/DESIGN.md](../candidates/h/DESIGN.md)). X is the plain alternative: C-rust plus a grid of bounding boxes and the exact test on every area whose box holds the point. H was tuned on seed 7 ([tuning-log.md](tuning-log.md)), nothing was kept, and it was frozen at 7500cba. Both were measured once on seed 42 on the AWS m7g.4xlarge, from commit df35527, from 2026-12-18 12:59 to 22:00 UTC. Raw output: `results/h/` and `results/x/`.

| Seed 42 | H at M-42 | X at M-42 | H at L-42 | X at L-42 | C-rust, Phase 5, L-42 |
|---|---:|---:|---:|---:|---:|
| Verdict | **pass** | **pass** | **pass** | **pass** | pass |
| Golden (postal and geo); correctness | 51/51; 5,000/5,000 | 51/51; 5,000/5,000 | 51/51; 2,000/2,000 | 51/51; 2,000/2,000 | – |
| Highest rate within the gate | 800 req/s | 800 req/s | 800 req/s | 800 req/s | 800 req/s |
| p99 at 100 req/s (gate 50 ms at M, 100 ms at L) | 0.68 ms | 0.67 ms | 6.31 ms | 6.17 ms | 5.47 ms |
| p99 at 800 req/s | 0.74 ms | 0.73 ms | 6.93 ms | 6.88 ms | – |
| Exact shape tests per query, p50 / p99 (100 req/s) | 0 / 2–3 | 0 / 9–10 | 0 / 8 | 0 / 40 | – |
| Steady-state memory | 0.23 GB | 0.20 GB | 1.81 GB | 1.78 GB | 1.66 GB |
| Stock freshness p99 | 0.01 s | 0 s | 0.02 s | 0.02 s | 0.01 s |
| Area change lag p99 (new gate: 5 s at M, 10 s at L) | 0.01 s | 0 s | 0.02 s | 0.01 s | – |
| Rate change propagation | 0.75 s | 0.75 s | 4.87 s | 4.89 s | 4.89 s |
| Cold start to first correct answer | 2.04 s | 1.14 s | 16.28 s | 11.97 s | 10.56 s |

No wrong answer and no unseen probe in any run, area probes included. Distinct zones in use (places on the map with a distinct set of areas over them, from the data card): 2,845 at M-42, 28,456 at L-42.

### What the numbers say

- **Drawn areas are cheap on top of postal zones.** Both candidates pass every gate at M and L with the same headroom as C-rust: 800 req/s, p99 under 7 ms at 10M SKUs. Points add about 0.1 ms at M and 0.7–0.8 ms at L to C-rust's p99, and about 0.15 GB of memory at L.
- **The H3 index does what it was built for, and it doesn't matter.** H runs 5 times fewer exact shape tests than X at L (p99 8 against 40). But X's extra tests don't show: H's p99 is the same as X's, about 0.1 ms worse at L, within run-to-run noise. A query spends its time on the listing, not on the shapes.
- **H costs more to start.** Building the cell index adds 4.3 s to the cold start at L (16.3 s against 12.0 s) and 0.9 s at M, and H holds 0.03 GB more memory than X.
- **Area events are not a problem for either.** A store shrinking its area is seen by the next probe: lag p99 0.01–0.02 s against a 5–10 s gate. H rebuilds only the cells the area touches; X swaps one polygon. Both are fast enough that the difference doesn't show.
- **So the plain grid wins on simplicity.** At the shape counts of this dataset (up to 46 areas over one place at L), a bounding-box grid plus the exact test is enough. An H3 index would start to pay off with far more areas, many more vertices per area, or a query that tests many points at once. None of those was measured.

### Caveats

- The areas are synthetic: rings of 64 vertices and simple hand-drawn shapes. Real areas drawn on a map can have hundreds of vertices, which makes each exact test more expensive and helps H.
- Only 18% (M) and 27% (L) of buyer points fall under any drawn area, so most queries test no shape at all (p50 0 for both).
- Every `env.json` records the tree as dirty. `setup.sh` refuses to copy a tree with uncommitted changes, and the local tree was clean at df35527, so the change happened on the instance after the copy. It's most likely a build step rewriting a tracked lock file. The Phase 6 runs show the same flag. This wasn't checked before the instance was removed.
