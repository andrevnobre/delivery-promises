# c-go · M-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 0.85 ms | 50 ms | pass |
| steady-state memory | 0.36 GB | 8 GB | pass |
| freshness p99 | 0 s | 5 s | pass |
| rate change propagation | 1.66 s | 120 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 0.39 | 0.89 | 0.94 | 0 | 0.36 | pass |
| 50 | 0.37 | 0.87 | 0.92 | 0 | 0.36 | pass |
| 100 | 0.35 | 0.85 | 0.91 | 0 | 0.36 | pass |
| 200 | 0.33 | 0.83 | 0.9 | 0 | 0.36 | pass |
| 400 | 0.32 | 0.81 | 0.87 | 0 | 0.36 | pass |
| 800 | 0.3 | 0.8 | 0.86 | 0 | 0.36 | pass |

## W2 freshness

Lag p50 0 s, p99 0 s (min 0, max 0), max 0 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 1.66 s (min 1.66, max 1.68). W1 p99 meanwhile 0.87 ms, before 0.86 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 3.86 s (min 3.84, max 3.96, 7 starts). Peak memory 0.31 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/c-go/M-42/20261215T210657Z`
