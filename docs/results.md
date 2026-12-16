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
