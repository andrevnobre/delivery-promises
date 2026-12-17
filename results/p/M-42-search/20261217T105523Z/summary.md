# p · M-42

Verdict: **pass**

Throughput: **200 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 44.58 ms | 50 ms | pass |
| steady-state memory | 3.86 GB | 8 GB | pass |
| freshness p99 | 0.15 s | 5 s | pass |
| rate change propagation | 1.26 s | 120 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 13.34 | 42.27 | 59.45 | 0 | 2.25 | pass |
| 50 | 13.23 | 44.77 | 62.88 | 0 | 2.28 | pass |
| 100 | 13.34 | 44.58 | 71.36 | 0 | 3.2 | pass |
| 200 | 13.49 | 44.9 | 61.85 | 0 | 3.64 | pass |
| 400 | 15.5 | 50.43 | 73.86 | 0 | 4.62 | over |
| 800 | 62,128.13 | 104,857.6 | 105,644.03 | 12 | 7.71 | over |

## W2 freshness

Lag p50 0.1 s, p99 0.15 s (min 0.14, max 0.17), max 0.17 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 1.26 s (min 1.26, max 1.28). W1 p99 meanwhile 95.38 ms, before 49.65 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 0.95 s (min 0.95, max 1.29, 7 starts). Peak memory 0.13 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/p/M-42-search/20261217T105523Z`
