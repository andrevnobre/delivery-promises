# x · M-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 0.67 ms | 50 ms | pass |
| steady-state memory | 0.2 GB | 8 GB | pass |
| freshness p99 | 0 s | 5 s | pass |
| area change lag p99 | 0 s | 5 s | pass |
| rate change propagation | 0.75 s | 120 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 0.38 | 0.69 | 0.79 | 0 | 0.2 | pass |
| 50 | 0.36 | 0.68 | 0.78 | 0 | 0.2 | pass |
| 100 | 0.35 | 0.67 | 0.84 | 0 | 0.2 | pass |
| 200 | 0.34 | 0.67 | 0.85 | 0 | 0.2 | pass |
| 400 | 0.32 | 0.69 | 0.89 | 0 | 0.21 | pass |
| 800 | 0.31 | 0.73 | 0.9 | 0 | 0.21 | pass |

## W2 freshness

Lag p50 0 s, p99 0 s (min 0, max 0), max 0 s. Unseen probes: 0. Wrong answers: 0.

Area change lag p50 0 s, p99 0 s (min 0, max 0). Unseen area probes: 0.

## W3 rate change

Propagation 0.75 s (min 0.75, max 0.75). W1 p99 meanwhile 4 ms, before 0.66 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 1.14 s (min 1.13, max 1.15, 7 starts). Peak memory 0.2 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/x/M-42-geo/20261218T151443Z`
