# c-go · L-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 8.49 ms | 100 ms | pass |
| steady-state memory | 3.21 GB | 16 GB | pass |
| freshness p99 | 0.02 s | 10 s | pass |
| rate change propagation | 14.05 s | 600 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 1.89 | 8.62 | 8.93 | 0 | 3.21 | pass |
| 50 | 1.85 | 8.49 | 8.86 | 0 | 3.21 | pass |
| 100 | 1.81 | 8.49 | 8.83 | 0 | 3.21 | pass |
| 200 | 1.76 | 8.44 | 8.81 | 0 | 3.22 | pass |
| 400 | 1.71 | 8.39 | 8.76 | 0 | 3.22 | pass |
| 800 | 1.66 | 8.36 | 8.71 | 0 | 3.59 | pass |

## W2 freshness

Lag p50 0.01 s, p99 0.02 s (min 0.02, max 0.02), max 0.02 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 14.05 s (min 14.02, max 14.11). W1 p99 meanwhile 8.51 ms, before 8.52 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 39.73 s (min 39.52, max 39.82, 7 starts). Peak memory 3.09 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/c-go/L-42/20261216T035337Z`
