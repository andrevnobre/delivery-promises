# The statistical promise

Phase 4. The rules are in [`accuracy-protocol.md`](accuracy-protocol.md) (frozen 2026-12-16); this page is how it's built and what came out. Code: `stats/` (`promise_stats`, uv).

## Evaluator (#31)

`promise_stats.history` loads a dataset's `delivery_history.parquet` as numpy arrays and replays a shipment with any transit: the service's working days from the dispatch day (national holidays off), then off the destination's municipal and state holidays. With the table's own transit it gives back every `promised_date` and `actual_date` of the history exactly (M-7: 797,696 of 797,696).

`promise_stats.evaluate` scores an offset per held-out shipment with the protocol's metrics (section 4): on time, mean promise in calendar days, worst (service, state) group with at least 200 shipments, lateness distribution, and the same split by how many fitting shipments the route (service, origin, municipality) had.

Seed 42 can't be loaded for tuning: `load(scale, 42)` raises, and May is read only with `--final`.

    cd stats
    uv run python -m promise_stats evaluate M              # seed 7: fit Jan–Mar, validate Apr
    uv run python -m promise_stats evaluate L --final      # seed 42: fit Jan–Apr, May holdout (once)

L loads and scores in about a second, with 1.5 GB peak.

### Baseline on seed 7 (validation, April)

| | Shipments | On time | Promise (days) | Worst group |
|---|---:|---:|---:|---|
| T, M-7 | 201,137 | 71.7% | 7.47 | 44.4% (heavy/PB) |
| T, L-7 | 1,004,599 | 70.7% | 7.71 | 53.4% (nextday/GO) |

Lateness of T at M-7, actual − promised in calendar days: ≤ −2: 5.3%, −1: 12.0%, 0: 54.4%, +1: 13.7%, +2: 5.3%, ≥ +3: 9.3%.

## Estimators and tuning (#32)

`promise_stats.estimators`. Each keeps, per group of routes, a histogram of offsets (clipped to −3…+12 working days) and promises the smallest offset that covers a share *q* of it. Groups, finest first: (service, origin, municipality), (service, origin, state), (service, state), service.

- **G**: the service's histogram only.
- **H**: the finest group with at least *n_min* fitting shipments.
- **S**: top-down from the service, each group's distribution is `(counts + k · parent's distribution) / (n + k)` (a Dirichlet prior centred on the parent). A route reads its finest group with data; a group with no shipments would get exactly its parent's distribution.

### Tuning log (seed 7 only)

1. **Grid** (`uv run python -m promise_stats tune M`, 56 s): *q* from 0.70 to 0.95 in steps of 0.0125; *n_min* ∈ {5, 10, 20, 30, 50, 100, 200}; *k* ∈ {1, 3, 10, 30, 100, 300}. Fit January–March, validate April, M-7.
2. **Margin.** A quantile per group moves in whole days, so on-time jumps in steps of a point or more, and the best configuration on April sits right on the line (S *q* = 0.825, *k* = 30: 90.06%). To leave room for a different seed and month, a configuration counts as passing on April only with **1 point of margin**: on time ≥ 91% and worst group ≥ 81%. Among those, the shortest mean promise per family.
3. **Chosen**, M-7 April:

| | Configuration | On time | Promise (days) | Worst group |
|---|---|---:|---:|---|
| T | – | 71.7% | 7.47 | 44.4% (heavy/PB) |
| G | *q* = 0.9125 | 97.0% | 10.25 | 93.0% (south/SC) |
| H | *q* = 0.85, *n_min* = 20 | 91.1% | 8.37 | 86.6% (heavy/ES) |
| S | *q* = 0.8375, *k* = 30 | 91.0% | 8.36 | 84.6% (heavy/DF) |

4. **Check on L-7** (not tuned on, same configurations): all three still pass. T 70.7% / 7.71 d; G 97.0% / 10.50 d; H 91.0% / 8.61 d (worst 84.8%); S 91.5% / 8.69 d (worst 88.6%).

Frozen here, before seed 42 is loaded. The final run refits these configurations on January–April of seed 42 and evaluates May once (#35).

What it says so far:

- **One number per service doesn't work.** G at *q* = 0.90 reaches 92% overall but a group sits at 79.9%; to lift the worst group over 80% it has to jump to 97% on time and promise 2.8 days more than the table. Lateness is a property of routes, not services.
- **Borrowing from coarser groups does.** H and S reach 91% on time with about 0.9 days more than the table (8.4 against 7.5), and the routes with no history at all (20% of April's shipments) do as well as the dense ones: they get their state's estimate, which is where the bias lives.
- **H and S are a tie** on M-7 (0.01 days apart) and 0.08 days apart on L-7. Under the decision rule (shortest at L, 0.05 days or less → the simpler wins), H is ahead.

## The statistical dataset (#33)

    uv run python -m promise_stats dataset M --estimator H       # → data/generated/M-7-stat-H
    uv run python -m promise_stats dataset M --final              # seed 42, fit on January–April (never May)

A copy of the dataset in which `rate_rows.parquet` carries the learned transit, `max(floor, transit + offset)`, with the offset of the municipality the keys fall in. Every other file is a symlink to the source, and the manifest records the estimator and the fitting period. The query side reads it as it is: Go, Rust, the oracle and every candidate load it with no change.

A row whose key range crosses municipalities with different offsets is split at their boundaries, and neighbours with the same offset stay one row. Keys in no municipality (gaps between area ranges, never a destination) go with the next piece. The fit uses the whole training period (January–April).

| H, seed 7 | Rate rows (source) | Build | Shipments looked up | Mismatches |
|---|---:|---:|---:|---:|
| S | 174,648 (173,780) | 0.1 s | 80,037 | 0 |
| M | 1,667,911 (1,657,584) | 0.9 s | 797,696 | 0 |
| L | 14,715,431 (14,670,426) | 9.5 s, 6.4 GB peak | 3,984,916 | 0 |

The check looks up every fitting shipment's (service, origin, key) in the new table and compares it with the estimator's promise. The new tables also pass the generator's structural validation (no overlaps, every event on an existing row), cover exactly the same keys as the source, and load in the reference.

**Rows grow by 0.3–0.6%.** That was the risk in the design, and it didn't happen. Most routes back off to (service, origin, state), and rate ranges don't cross states, so a state-level offset changes a row's transit without splitting it. Only municipalities with their own estimate (at least 20 fitting shipments, and a different offset from the next municipality) cut a row.

## Same query path (#34)

The oracle's answers for the statistical dataset come from the same workload with the harness's new `--variant`:

    cd harness && uv run python -m promise_harness expected M --seed 7 --variant stat-H   # → data/workloads/M-7-stat-H

The queries are symlinks to M-7's; only `expected.jsonl` is new (5,000 queries, about 6 minutes).

**Correctness.** C-rust and C-go, unchanged at 3bd8464, started on `data/generated/M-7-stat-H`: **5,000 of 5,000** answers equal the oracle's (`check --workloads M-7-stat-H`). The same C-rust checked against the deterministic answers fails 4,995 of 5,000, so the check does tell the two tables apart.

**Speed.** A quick check, not a protocol measurement: C-rust on an Apple M3 Pro, W1 at 100 and 800 req/s, 20 s warm-up and 60 s measured, the same schedules on each dataset.

| C-rust, M-7 | p50 | p99 | p99.9 |
|---|---:|---:|---:|
| Table, 100 req/s | 1.51 ms | 3.90 ms | 13.3 ms |
| Statistical, 100 req/s | 1.45 ms | 3.32 ms | 5.1 ms |
| Table, 800 req/s | 0.34 ms | 1.05 ms | 21.7 ms |
| Statistical, 800 req/s | 0.32 ms | 0.72 ms | 2.5 ms |

The differences are within run-to-run noise on a laptop. The table has 0.6% more rows, and the query does the same work. The benchmark results hold for the statistical promise (protocol section 11).

**Listing effect, preview on seed 7** (`uv run python -m promise_stats listing M-7`). The final figure is on M-42 (#35). The 3,275 correctness queries with no filter cover 11.3 M deliverable (SKU, query) pairs:

| | Table | Statistical (H) |
|---|---:|---:|
| Deliverable SKUs shown "up to 2 days" | 25.5% | 20.6% |

- 19% of the SKUs that were "up to 2 days" leave that filter.
- On the first pages (128,809 SKUs found in both answers), 40% change tier: 35% get slower and 6% faster.
- The price of an honest promise is a shorter fast shelf.

## The ceiling (protocol section 7)

`promise_stats.ceiling` reads `history_truth.parquet` and the generator's rules, and takes the exact quantile of each route's offset distribution: bias, plus remote extra (only its probability, since the draw per municipality isn't recorded), plus noise and the late tail. It's for the report only.

The same tuning rule as the others (seed 7, April, 1 point of margin) picks *q* = 0.85:

| M-7, April | On time | Promise (days) | Worst group |
|---|---:|---:|---:|
| Ceiling, *q* = 0.84 | 90.2% | 8.23 | 86.0% |
| Ceiling, *q* = 0.85 (chosen) | 91.3% | 8.37 | 87.1% |
| H (chosen) | 91.1% | 8.37 | 86.6% |
| S (chosen) | 91.0% | 8.36 | 84.6% |

**H and S are at the ceiling.** At the same on-time rate, knowing the true route effects saves nothing measurable. Without the margin, aiming at exactly 90%, the best possible promise is about 0.14 days shorter. That's the price of the margin, not of the estimator. On this synthetic history, the signal sits at the state level, and a few hundred shipments per (service, origin, state) are enough to find it.

## Final result (#35)

H wins on the May holdout of seed 42: at L, 91.1% on time with a mean promise of 8.09 days, against the table's 70.3% and 7.22 days. That equals the ceiling. Full tables and the listing effect on M-42 are in [results.md](results.md#phase-4-the-statistical-promise).
