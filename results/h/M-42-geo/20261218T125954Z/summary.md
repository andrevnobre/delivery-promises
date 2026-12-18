# h · M-42

Verdict: **pass**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 0.68 ms | 50 ms | pass |
| steady-state memory | 0.23 GB | 8 GB | pass |
| freshness p99 | 0.01 s | 5 s | pass |
| area change lag p99 | 0.01 s | 5 s | pass |
| rate change propagation | 0.75 s | 120 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 0.39 | 0.7 | 0.8 | 0 | 0.23 | pass |
| 50 | 0.37 | 0.68 | 0.77 | 0 | 0.23 | pass |
| 100 | 0.36 | 0.68 | 0.84 | 0 | 0.23 | pass |
| 200 | 0.34 | 0.68 | 0.87 | 0 | 0.23 | pass |
| 400 | 0.32 | 0.7 | 0.9 | 0 | 0.23 | pass |
| 800 | 0.32 | 0.74 | 0.92 | 0 | 0.23 | pass |

## W2 freshness

Lag p50 0 s, p99 0.01 s (min 0.01, max 0.01), max 0.01 s. Unseen probes: 0. Wrong answers: 0.

Area change lag p50 0 s, p99 0.01 s (min 0.01, max 0.01). Unseen area probes: 0.

## W3 rate change

Propagation 0.75 s (min 0.75, max 0.77). W1 p99 meanwhile 4.41 ms, before 0.68 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 2.04 s (min 2.04, max 2.15, 7 starts). Peak memory 0.18 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/h/M-42-geo/20261218T125954Z`
