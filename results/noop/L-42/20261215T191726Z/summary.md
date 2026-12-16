# noop · L-42

Verdict: **calibration**

Throughput: **800 req/s** (highest rate with median p99 within the gate and no errors)

| Gate | Value | Limit | |
|---|---:|---:|---|
| p99 at 100 req/s | 0.17 ms | 100 ms | pass |
| steady-state memory | 0.01 GB | 16 GB | pass |

## W1 ladder (median of repetitions)

| Offered req/s | p50 ms | p99 ms | p99.9 ms | Errors | Memory max GB | |
|---:|---:|---:|---:|---:|---:|---|
| 25 | 0.13 | 0.2 | 0.32 | 0 | 0.01 | pass |
| 50 | 0.12 | 0.18 | 0.31 | 0 | 0.01 | pass |
| 100 | 0.12 | 0.17 | 0.3 | 0 | 0.01 | pass |
| 200 | 0.11 | 0.16 | 0.26 | 0 | 0.01 | pass |
| 400 | 0.1 | 0.15 | 0.23 | 0 | 0.02 | pass |
| 800 | 0.1 | 0.14 | 0.25 | 0 | 0.02 | pass |

## W4 cold build

First correct answer after 0.1 s (min 0.1, max 0.1, 1 starts). Peak memory 0.01 GB. Index on disk 0 GB.

Files: `/home/ubuntu/delivery-promises/results/noop/L-42/20261215T191726Z`
