# a · S-42

Verdict: **fail**

Throughput: **0 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | – | 50 ms | **fail** |
| steady-state memory | – | 8 GB | **fail** |
| freshness p99 | 12.66 s | 5 s | **fail** |
| rate change propagation | 338.25 s | 120 s | **fail** |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 29.77 | 289.54 | 313.6 | 0 | 4.2 | over |

## W2 freshness

Lag p50 1.79 s, p99 12.66 s (min 12.45, max 15.87), max 12.66 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 338.25 s (min 326.19, max 338.25). W1 p99 meanwhile 15,113.97 ms, before 349.68 ms. Wrong answers: 53.

## W4 cold build

First correct answer after 95.84 s (min 94.64, max 105.24, 7 starts). Peak memory 4.24 GB. Index on disk 4.44 GB.

Files: `/home/ubuntu/delivery-promises/results/a/S-42/20261216T093954Z`
