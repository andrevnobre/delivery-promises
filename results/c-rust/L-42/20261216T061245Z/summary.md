# c-rust · L-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 5.47 ms | 100 ms | pass |
| steady-state memory | 1.66 GB | 16 GB | pass |
| freshness p99 | 0.01 s | 10 s | pass |
| rate change propagation | 4.89 s | 600 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 1.27 | 5.18 | 7.63 | 0 | 1.66 | pass |
| 50 | 1.26 | 5.18 | 7.15 | 0 | 1.66 | pass |
| 100 | 1.25 | 5.47 | 8.03 | 0 | 1.66 | pass |
| 200 | 1.33 | 6.03 | 8.41 | 0 | 1.66 | pass |
| 400 | 1.49 | 6.44 | 8.59 | 0 | 1.66 | pass |
| 800 | 1.57 | 6.46 | 8.64 | 0 | 1.67 | pass |

## W2 freshness

Lag p50 0.01 s, p99 0.01 s (min 0.01, max 0.01), max 0.11 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 4.89 s (min 4.38, max 4.91). W1 p99 meanwhile 6 ms, before 5.59 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 10.56 s (min 10.36, max 10.67, 7 starts). Peak memory 1.65 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/c-rust/L-42/20261216T061245Z`
