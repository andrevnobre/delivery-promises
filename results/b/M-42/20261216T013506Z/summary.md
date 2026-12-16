# b · M-42

Verdict: **fail**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 18.75 ms | 50 ms | pass |
| steady-state memory | 8.01 GB | 8 GB | **fail** |
| freshness p99 | 1.67 s | 5 s | pass |
| rate change propagation | 1.85 s | 120 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 4.37 | 19.17 | 20.48 | 0 | 8 | pass |
| 50 | 4.28 | 18.96 | 20.56 | 0 | 8.01 | pass |
| 100 | 4.17 | 18.75 | 20.56 | 0 | 8.01 | pass |
| 200 | 4.07 | 18.67 | 20.78 | 0 | 8.02 | pass |
| 400 | 4.05 | 18.5 | 20.61 | 0 | 8.02 | pass |
| 800 | 4.21 | 18.67 | 22.29 | 0 | 8.02 | pass |

## W2 freshness

Lag p50 0.63 s, p99 1.67 s (min 1.36, max 1.76), max 1.79 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 1.85 s (min 1.84, max 1.87). W1 p99 meanwhile 34.98 ms, before 19.41 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 32.51 s (min 29.99, max 32.81, 7 starts). Peak memory 7.64 GB. Index on disk 0.4 GB.

Files: `/home/ubuntu/delivery-promises/results/b/M-42/20261216T013506Z`
