# w · M-42

Verdict: **fail**

Throughput: **0 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | – | 50 ms | **fail** |
| steady-state memory | – | 8 GB | **fail** |
| freshness p99 | 89.81 s | 5 s | **fail** |
| rate change propagation | 147.94 s | 120 s | **fail** |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 24.48 | 3,074.05 | 3,467.26 | 0 | 0.25 | over |

## W2 freshness

Lag p50 49.75 s, p99 89.81 s (min 89.6, max 98.52), max ∞ s. Unseen probes: 3. Wrong answers: 0.

## W3 rate change

Propagation 147.94 s (min 147.63, max 149.21). W1 p99 meanwhile 196,823.62 ms, before 430,848.25 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 0.96 s (min 0.95, max 0.98, 7 starts). Peak memory 0.14 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/w/M-42-search/20261217T155717Z`
