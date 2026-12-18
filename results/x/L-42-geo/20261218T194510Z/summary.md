# x · L-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 6.17 ms | 100 ms | pass |
| steady-state memory | 1.78 GB | 16 GB | pass |
| freshness p99 | 0.02 s | 10 s | pass |
| area change lag p99 | 0.01 s | 10 s | pass |
| rate change propagation | 4.89 s | 600 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 1.52 | 5.63 | 7.85 | 0 | 1.77 | pass |
| 50 | 1.51 | 5.68 | 7.86 | 0 | 1.77 | pass |
| 100 | 1.53 | 6.17 | 8.69 | 0 | 1.78 | pass |
| 200 | 1.64 | 6.64 | 9.13 | 0 | 1.78 | pass |
| 400 | 1.82 | 7.03 | 9.32 | 0 | 1.79 | pass |
| 800 | 1.82 | 6.88 | 9.24 | 0 | 1.8 | pass |

## W2 freshness

Lag p50 0.01 s, p99 0.02 s (min 0.02, max 0.02), max 0.02 s. Unseen probes: 0. Wrong answers: 0.

Area change lag p50 0 s, p99 0.01 s (min 0.01, max 0.01). Unseen area probes: 0.

## W3 rate change

Propagation 4.89 s (min 4.88, max 4.91). W1 p99 meanwhile 80.56 ms, before 6.14 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 11.97 s (min 11.86, max 12.17, 7 starts). Peak memory 1.75 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/x/L-42-geo/20261218T194510Z`
