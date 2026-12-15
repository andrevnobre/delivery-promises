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

**Baseline** (commit 15eff1f), M-7:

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

**Baseline** (commit beb02c2):

- M-7: p50 1.56 ms, p99 4.4 ms.
- L-7: p50 4.17 ms, p99 19.3 ms, p99.9 65 ms.

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | `lib/rust`: the two `lib/go` changes. Holidays as a bitset per area instead of a `HashSet`. The arrival cache as a list per (location, service), each behind its own lock, instead of one `HashMap` behind one `RwLock` | M-7 p99 4.4 → 3.96 ms. L-7 p50 4.17 → 3.29 ms, p99 19.3 → 14.7 ms. Expected answers equal on M-7 (5000) and L-7 (2000) | **Yes** |

## A (S only, amendment 3)

**Baseline** (commit 0554418), quick run on S-7, quiet machine: p99 199 ms already at 25 req/s; freshness p99 23.5 s; a rate change not visible within W3's 15 minutes; index 5.3 GB; golden 32/32, correctness 200/200.

| # | Tried | Before → after | Kept |
|---|---|---|---|
| 1 | B's page change (#5 there): the page scores only to sort by tier, total from the counts, index sorted by (`cat`, `rank`) | p99 at 25 req/s 199 → 164 ms. Freshness 23.5 → 27.8 s (one sample each, within noise). Golden 32/32, correctness 200/200 | **Yes** |

A's costs are in the documents: ~13,000 ranges per SKU, all rewritten by any stock event and rematerialized by any rate change. Nothing in a query can fix that, so the session stopped here.

## B

M-7 only: L needs a 12 GB heap, and Docker Desktop has 8.3 GB (open with André).

**Baseline** (commit 1487af7). Quick run, quiet machine:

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
