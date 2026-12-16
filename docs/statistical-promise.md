# The statistical promise

Phase 4. The rules are in [`accuracy-protocol.md`](accuracy-protocol.md) (frozen 2026-12-16); this page is how it's built and what came out. Code: `stats/` (`promise_stats`, uv).

## Evaluator (#31)

`promise_stats.history` loads a dataset's `delivery_history.parquet` as numpy arrays and replays a shipment with any transit: the service's working days from the dispatch day (national holidays off), then off the destination's municipal and state holidays. With the table's own transit it gives back every `promised_date` and `actual_date` of the history exactly (M-7: 797,696 of 797,696).

`promise_stats.evaluate` scores an offset per held-out shipment with the protocol's metrics (section 4): on time, mean promise in calendar days, worst (service, state) group with at least 200 shipments, lateness distribution, and the same split by how many fitting shipments the route (service, origin, municipality) had.

Seed 42 can't be loaded for tuning: `load(scale, 42)` raises, and May is read only with `--final`.

    cd stats
    uv run python -m promise_stats evaluate M              # seed 7: fit Jan–Mar, validate Apr
    uv run python -m promise_stats evaluate L --final      # seed 42: fit Jan–Apr, May holdout (once)

L loads and scores in about a second, with 1.5 GB peak.

### Baseline on seed 7 (validation, April)

| | Shipments | On time | Promise (days) | Worst group |
|---|---:|---:|---:|---|
| T, M-7 | 201,137 | 71.7% | 7.47 | 44.4% (heavy/PB) |
| T, L-7 | 1,004,599 | 70.7% | 7.71 | 53.4% (nextday/GO) |

Lateness of T at M-7, actual − promised in calendar days: ≤ −2: 5.3%, −1: 12.0%, 0: 54.4%, +1: 13.7%, +2: 5.3%, ≥ +3: 9.3%.
