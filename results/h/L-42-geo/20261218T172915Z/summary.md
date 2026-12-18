# h · L-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 6.31 ms | 100 ms | pass |
| steady-state memory | 1.81 GB | 16 GB | pass |
| freshness p99 | 0.02 s | 10 s | pass |
| area change lag p99 | 0.02 s | 10 s | pass |
| rate change propagation | 4.87 s | 600 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 1.59 | 5.74 | 8.05 | 0 | 1.8 | pass |
| 50 | 1.59 | 5.84 | 8 | 0 | 1.81 | pass |
| 100 | 1.6 | 6.31 | 8.75 | 0 | 1.81 | pass |
| 200 | 1.72 | 6.76 | 9.21 | 0 | 1.82 | pass |
| 400 | 1.9 | 7.12 | 9.36 | 0 | 1.83 | pass |
| 800 | 1.91 | 6.93 | 9.34 | 0 | 1.84 | pass |

## W2 freshness

Lag p50 0.01 s, p99 0.02 s (min 0.02, max 0.02), max 0.02 s. Unseen probes: 0. Wrong answers: 0.

Area change lag p50 0.01 s, p99 0.02 s (min 0.02, max 0.02). Unseen area probes: 0.

## W3 rate change

Propagation 4.87 s (min 4.84, max 4.9). W1 p99 meanwhile 69.1 ms, before 6.28 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 16.28 s (min 16.08, max 16.38, 7 starts). Peak memory 1.78 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/h/L-42-geo/20261218T172915Z`
