# Plan

## Goal

Find, by measurement, the best-performing way to compute delivery promises (delivery methods and estimated dates) for a very large catalog and every region of a country, so they can be used to **filter and sort product listings and search results**. Brazil first. Everything is synthetic.

This is a learning project. The output is code, a reproducible benchmark and a report. It is not a product.

## The question

Given a postal code (CEP) and a product query (category, search term), return the products that can be delivered there, with their fastest delivery tier, fast enough to serve a listing page. Keep it fresh when stock changes, and cheap to rebuild when carrier tables change.

## Domain model (summary)

Full spec in `docs/domain.md` (P0-1).

- **Location**: anywhere that ships: distribution centers, stores (ship-from-store), marketplace sellers. Each has a handling time, a cutoff time and a calendar.
- **Carrier rate table**: rows of `(CEP range, weight band) → price, transit days`, per origin and service. Real tables have tens of thousands of rows; each carrier slices CEPs differently.
- **Calendar**: business days, national, state and municipal holidays, carrier-specific non-working days.
- **SKU**: weight and dimensions (weight class), and stock per location.
- **Promise**: for a SKU and a CEP, the best delivery method over all locations with stock, as a date and as a **tier** (same day, 1 day, 2 days, ... 10+ days).

## The core idea to test

The product × CEP matrix is too big to build. Split it by how fast each part changes:

1. **CEP → zone.** Overlay the CEP ranges of every rate table. The resulting elementary intervals are zones where no table changes its answer. Changes almost never.
2. **(location, zone, weight class) → tier and methods.** Precomputed from the rate tables and calendar (deterministic), or from delivery history (statistical). Changes when tables or calendars change.
3. **SKU → locations with stock.** Sparse, changes all the time.

A listing filter then becomes a set intersection: "does this SKU have stock in any location that serves this zone within X days?" Sorting by fastest delivery is the same check, tier by tier.

Both promise types end up in the same table (2), so the query side does not care where the numbers came from.

## Candidate architectures

| | Idea | Expected weak spot |
|---|---|---|
| **0. Oracle** | Compute every promise directly from raw tables, slowly. Ground truth for correctness. | Speed, by design |
| **A. Fully materialized** | Each product document in the search index carries `zone:tier` tokens. | Index size; a rate table change means reindexing everything |
| **B. Query-time expansion** | Each product carries only `locations_with_stock`. The query turns the CEP into "locations serving this zone within X days" and filters on that. | Large filter clauses when there are many locations |
| **C. Bitmap sidecar** | A dedicated service holds Roaring bitmaps (stock per SKU, serving locations per zone and tier) and filters or post-filters search results. | Pagination and facet counts across two systems |

C is written in both **Rust and Go** from the same spec. The benchmark picks the language as well as the architecture. Every candidate must match the oracle on a sampled set of (SKU, CEP) pairs, 100%.

## Synthetic data

- **Geography**: real IBGE municipality list (public: coordinates, state, population) with invented, hierarchical CEP ranges.
- **Network**: DCs, ship-from-store locations and marketplace sellers.
- **Carriers**: around 8, with different CEP granularity, restricted areas, cutoffs and calendars.
- **Catalog and stock**: weight classes, skewed stock distribution, a stream of stock events.
- **Delivery history**: generated with noise and delays, to train the statistical promise.
- **Scales**: S (10k SKUs, 5 locations), M (1M SKUs, 50 locations), L (10M variants, 500 locations).

## Benchmark (to be frozen before any results)

Written in `docs/benchmark-protocol.md` and committed before any candidate runs. Measured together, on the same machine:

- latency p50 and p99 of a listing page query (filter, and sort by fastest tier)
- throughput (QPS) at a fixed latency budget
- memory
- full rebuild time after a rate table change
- freshness: time from a stock event to the change being visible in results

## Phases

| Phase | Outcome |
|---|---|
| 0. Spec and oracle | Domain spec, calendar, CEP zones, reference implementation, golden tests |
| 1. Synthetic data | Generator for all scales, with a data card |
| 2. Harness and protocol | Workloads, measurement harness, frozen criteria |
| 3. Candidates | A, B, C (Rust and Go), all checked against the oracle |
| 4. Statistical promise | Tier table learned from delivery history, same query path |
| 5. Report | Results, trade-offs, what won and why |

## Phase 0 tasks

- [x] P0-1: Domain spec (`docs/domain.md`)
- [ ] P0-2: Business-day calendar and delivery date arithmetic
- [ ] P0-3: CEP zones from overlapping rate tables
- [ ] P0-4: Reference oracle: promise for one (SKU, CEP), and brute-force listing filter
- [ ] P0-5: Golden test cases written by hand

The oracle and the data generator are in Python (uv). They only need to be correct and readable; speed is the candidates' job.

## Open questions

- Which open-source search engine hosts A and B (OpenSearch, Typesense, Meilisearch, Tantivy)? Decided in Phase 2.
- Pickup points (search by radius) are left out for now.
- How to compare deterministic and statistical promises for accuracy, not only speed (needs a held-out slice of synthetic history).
