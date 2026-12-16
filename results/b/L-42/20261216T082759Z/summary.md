# b · L-42

Verdict: **fail**

Throughput: **0 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | – | 100 ms | **fail** |
| steady-state memory | – | 16 GB | **fail** |
| freshness p99 | 7.23 s | 10 s | pass |
| rate change propagation | 15.32 s | 600 s | pass |
| correctness | – | – | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 13.26 | 216.57 | 233.47 | 0 | 17.01 | over |

## W2 freshness

Lag p50 1.83 s, p99 7.23 s (min 6.83, max 7.62), max 7.75 s. Unseen probes: 0. Wrong answers: 0.

## W3 rate change

Propagation 15.32 s (min 15.12, max 15.73). W1 p99 meanwhile 172.83 ms, before 129.21 ms. Wrong answers: 0.

## W4 cold build

First correct answer after 167.23 s (min 165.11, max 171.56, 7 starts). Peak memory 17.22 GB. Index on disk 1.97 GB.

Files: `/home/ubuntu/delivery-promises/results/b/L-42/20261216T082759Z`
