# c-rust · M-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 0.59 ms | 50 ms | pass |
| steady-state memory | 0.2 GB | 8 GB | pass |
| freshness p99 | 0 s | 5 s | pass |
| rate change propagation | 0.76 s | 120 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 0.32 | 0.62 | 0.68 | 0 | 0.2 | pass |
| 50 | 0.3 | 0.59 | 0.67 | 0 | 0.2 | pass |
| 100 | 0.29 | 0.59 | 0.69 | 0 | 0.2 | pass |
| 200 | 0.28 | 0.58 | 0.72 | 0 | 0.2 | pass |
| 400 | 0.26 | 0.58 | 0.76 | 0 | 0.2 | pass |
| 800 | 0.26 | 0.62 | 0.79 | 0 | 0.2 | pass |

## W2 freshness

Lag p50 0 s, p99 0 s (min 0, max 0), max 0 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 0.76 s (min 0.76, max 0.76). W1 p99 meanwhile 3.23 ms, before 0.58 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 1.04 s (min 1.03, max 1.05, 7 starts). Peak memory 0.14 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/c-rust/M-42/20261215T232113Z`
