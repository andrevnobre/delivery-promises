# Accuracy protocol (statistical promise)

> **Status: FROZEN on 2026-12-16**, before any estimator was fitted. Approved by André as drafted. This commit is the pre-registration. Any change from here on is an amendment at the end of this file, with its date and reason; results measured before an amendment are kept and reported.

## 1. Question

The deterministic promise takes transit days straight from the carrier's rate table. Can a promise learned from delivery history be **more honest** (more deliveries on or before the promised date) and still **short**, when most routes have only a handful of past shipments?

Speed is not the question here. The statistical promise goes into the same promise table as the deterministic one, so the query side doesn't change (benchmark protocol, section 11). Phase 4 checks that claim (#34) but doesn't run a benchmark.

## 2. What is learned

For a shipment, the **offset** is `actual_days − promised_days`: how many carrier working days late (positive) or early (negative) it was, compared with the table, before a destination holiday moves the date. An estimator learns a function

    offset(service, origin, destination key) → integer working days

and the statistical promise uses `transit = table transit + offset`, floored at 0 for same-day services and at 1 for the others (the same floors the history uses). The rest of the domain spec stays as it is: calendars, cutoff, handling, destination holidays, the per-method choice and tier.

The offset doesn't depend on weight or on the SKU. An estimator may use any column of `delivery_history.parquet` from the fitting period, and the dataset's own geography (municipality → state). It may **never** read `history_truth.parquet`.

## 3. Data and splits

From `delivery_history.parquet` (data card, "Delivery history"):

| Use | Seed | Shipments dispatched in |
|---|---|---|
| Fitting, while tuning | 7 | January–March 2027 |
| Validation, while tuning | 7 | April 2027 |
| Final fitting | 42 | January–April 2027 (the whole `train` period) |
| Final evaluation | 42 | May 2027 (`holdout`), **read once** |

Every choice (estimator family, minimum counts, shrinkage strength, quantile level) is made on seed 7 and written down in a tuning log before seed 42 is touched. After that, the chosen configuration is refitted on January–April of seed 42 and evaluated once on May.

Tuning is on **M**. The final evaluation runs at **M and L**. S is for development only.

## 4. Metrics

All per held-out shipment, replaying it with its own dispatch day, service, origin and destination key. The promised date is recomputed with the reference calendar from the estimated transit.

| Metric | Definition |
|---|---|
| **On time** | Share of shipments with `actual_date ≤ promised date` |
| **Promise length** | Mean calendar days from dispatch day to promised date |
| **Worst group** | Lowest on-time rate over (service, destination state) groups with at least 200 held-out shipments |
| Early / late | Distribution of `actual_date − promised date`, in calendar days |
| By density | On time and promise length for routes (service, origin, municipality) with 0, 1–9 and 10+ fitting shipments |
| Listing effect | On the M-42 correctness queries of the benchmark: share of (SKU, query) pairs whose tier changes, and share of SKUs that leave the "up to 2 days" filter (`max_tier` = 2) |

On seed 7 (M, April), the deterministic table is on time for 71% of shipments, and 112 of 148 (service, state) groups have at least 200 shipments (98.7% of shipments).

## 5. Estimators

At least these three, plus the baseline:

| | Estimator |
|---|---|
| **T** | Baseline: the deterministic table (offset 0) |
| **G** | One quantile of the offset per service |
| **H** | Hierarchy with back-off: (service, origin, municipality) → (service, origin, state) → (service, state) → service; the first level with at least *n* fitting shipments gives the quantile |
| **S** | Shrinkage: an estimate per group, pulled toward its parent group's estimate by the group's count (strength *k*); quantile taken from the shrunk distribution |

The quantile level *q* is a parameter of each estimator, tuned on seed 7 to meet the target below. Other estimators may be added while tuning, if they're written down in the tuning log.

## 6. Decision rule

An estimator **passes** if, on the final evaluation:

1. **on time ≥ 90%** overall, and
2. **worst group ≥ 80%** on time,

at both M and L. Among those that pass, the one with the **shortest mean promise at L** wins. If two are within 0.05 days of each other, the simpler one wins, in the order G, H, S.

If none passes, nothing wins, and the report says so and shows how close each one got.

The baseline T isn't expected to pass (71% on time). It's reported for reference.

## 7. Ceiling

For the report only: the same metrics for an estimator that **does** read `history_truth.parquet`. It knows each route's true bias and late-tail probability, plus the generator's remote and noise distributions, and takes the exact quantile. It shows how much of the gap to the best possible promise each estimator closes. It doesn't compete.

## 8. Out of scope

- Learning handling time or cutoff behaviour (the history only records carrier transit).
- Weight, season and day-of-week effects (the generator has none).
- Promises as distributions or confidence ranges in the response; the promise stays one date and one tier.
- Online updating as new shipments arrive.

## Amendments

None yet.
