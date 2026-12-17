# Plan

## Goal

Find, by measurement, the best-performing way to compute delivery promises (delivery methods and estimated dates) for a very large catalog and every region of a country, so they can be used to **filter and sort product listings and search results**. Everything is synthetic.

The core is **country-agnostic**: what differs between countries (postal code format, administrative areas, holidays, time zones) sits behind a country adapter. Brazil is the first adapter; a second, small country (Portugal) is added later to prove the core does not depend on Brazil.

This is a learning project. The output is code, a reproducible benchmark and a report. It is not a product.

## The question

Given a postal code and a product query (category, search term), return the products that can be delivered there, with their fastest delivery tier, fast enough to serve a listing page. Keep it fresh when stock changes, and cheap to rebuild when carrier tables change.

## Domain model (summary)

Full spec in `docs/domain.md` (P0-1).

- **Location**: anywhere that ships: distribution centers, stores (ship-from-store), marketplace sellers. Each has a handling time, a cutoff time and a calendar.
- **Carrier rate table**: rows of `(postal range, weight band) → price, transit days`, per origin and service. Postal codes become order-preserving integer keys, so ranges and prefixes are intervals in any country. Real tables have tens of thousands of rows; each carrier slices the country differently.
- **Calendar**: business days, holidays attached to any level of the administrative area tree (in Brazil: national, state, municipal), carrier-specific non-working days.
- **SKU**: weight and dimensions (weight class), and stock per location.
- **Promise**: for a SKU and a postal code, the best delivery method over all locations with stock, as a date and as a **tier** (same day, 1 day, 2 days, ... 10+ days).

## The core idea to test

The product × postal code matrix is too big to build. Split it by how fast each part changes:

1. **Postal key → zone.** Overlay the postal ranges of every rate table. The resulting elementary intervals are zones where no table changes its answer. Changes almost never.
2. **(location, zone, weight class) → tier and methods.** Precomputed from the rate tables and calendar (deterministic), or from delivery history (statistical). Changes when tables or calendars change.
3. **SKU → locations with stock.** Sparse, changes all the time.

A listing filter then becomes a set intersection: "does this SKU have stock in any location that serves this zone within X days?" Sorting by fastest delivery is the same check, tier by tier.

Both promise types end up in the same table (2), so the query side does not care where the numbers came from.

## Candidate architectures

| | Idea | Expected weak spot |
|---|---|---|
| **0. Oracle** | Compute every promise directly from raw tables, slowly. Ground truth for correctness. | Speed, by design |
| **A. Fully materialized** | Each product document in the search index carries `zone:tier` tokens. | Index size; a rate table change means reindexing everything |
| **B. Query-time expansion** | Each product carries only `locations_with_stock`. The query turns the postal code into "locations serving this zone within X days" and filters on that. | Large filter clauses when there are many locations |
| **C. Bitmap sidecar** | A dedicated service holds Roaring bitmaps (stock per SKU, serving locations per zone and tier) and filters or post-filters search results. | Pagination and facet counts across two systems |

C is written in both **Rust and Go** from the same spec. The benchmark picks the language as well as the architecture. Every candidate must match the oracle on a sampled set of (SKU, postal code) pairs, 100%.

## Synthetic data

- **Geography (Brazil)**: real IBGE municipality list (public: coordinates, state, population) with invented, hierarchical CEP ranges. Each municipality gets a share of its state's CEP block proportional to its population (decided 2026-12-14), so CEP density looks like the real one without using real CEP data.
- **Geography (Portugal, later)**: real district and municipality list with invented postal ranges, at a small scale, to check portability.
- **Network**: DCs, ship-from-store locations and marketplace sellers.
- **Carriers**: around 8, with different postal range granularity, restricted areas, cutoffs and calendars.
- **Catalog and stock**: weight classes, skewed stock distribution, a stream of stock events.
- **Delivery history**: generated with noise and delays, to train the statistical promise.
- **Scales**: S (10k SKUs, 5 locations), M (1M SKUs, 50 locations), L (10M variants, 500 locations).

## Benchmark (to be frozen before any results)

Frozen in [`docs/benchmark-protocol.md`](docs/benchmark-protocol.md) on 2026-12-14, before any candidate was written. Measured together, on the same machine:

- latency p50 and p99 of a listing page query (filter, and sort by fastest tier)
- throughput (QPS) at a fixed latency budget
- memory
- full rebuild time after a rate table change
- freshness: time from a stock event to the change being visible in results

## Phases

| Phase | Outcome |
|---|---|
| 0. Spec and oracle | Domain spec, calendar, postal zones, reference implementation, golden tests |
| 1. Synthetic data | Generator for all scales, with a data card |
| 2. Harness and protocol | Workloads, measurement harness, frozen criteria |
| 3. Candidates | A, B, C (Rust and Go), all checked against the oracle |
| 4. Statistical promise | Tier table learned from delivery history, same query path |
| 5. Report | Results, trade-offs, what won and why |

## Phase 0 tasks

- [x] P0-1: Domain spec (`docs/domain.md`)
- [x] P0-2: Business-day calendar and delivery date arithmetic
- [x] P0-3: Postal zones from overlapping rate tables
- [x] P0-4: Reference oracle: promise for one (SKU, postal code), and brute-force listing filter
- [x] P0-5: Golden test cases written by hand
- [x] P0-6: Country adapter interface, with the Brazil adapter

## Phase 1 tasks

- [x] P1-1: Geography: municipalities and CEP ranges (#7)
- [x] P1-2: Holidays (#8)
- [x] P1-3: Fulfilment network (#9)
- [x] P1-4: Carriers, services and rate tables (#10)
- [x] P1-5: Catalog and stock, with a stock event stream (#11)
- [x] P1-6: Delivery history (#12)
- [x] P1-7: Output format, data card and validation (#13)

## Phase 2 tasks

- [x] P2-1: Categories and relevance scores (#14)
- [x] P2-2: Candidate interface (#15)
- [x] P2-3: Workload generator (#16)
- [x] P2-4: Load generator (#17)
- [x] P2-5: Correctness checker (#18)
- [x] P2-6: Resource, freshness and rebuild measurements (#19)
- [x] P2-7: Runner and results format (#20)

The oracle and the data generator are in Python (uv). They only need to be correct and readable; speed is the candidates' job.

## Phase 3 tasks

- [x] P3-1: Promise table spec and Python reference (#21)
- [x] P3-2: Go library: loader and promise table (#22)
- [x] P3-3: Rust library: loader and promise table (#23)
- [x] P3-4: Candidate C-go: bitmap sidecar (#24). Correct at S, M and L; tuned (#29); the full M-7 run passes every gate, up to 800 req/s
- [x] P3-5: Candidate C-rust: bitmap sidecar (#25). Correct at S, M and L; tuned (#29); the full M-7 run passes every gate, up to 800 req/s (p99 at 100 req/s 4.2 ms)
- [x] P3-6: Candidate A: fully materialized in OpenSearch (#26). Built at S only (amendment 3): no exact materialization fits at M (1.4 × 10¹¹ tier tokens). Correct at S, fails every other gate
- [x] P3-7: Candidate B: query-time expansion in OpenSearch (#27). Correct at S and M; tuned (#29); the full M-7 run passes every gate, up to 800 req/s (p99 at 100 req/s 22.7 ms, memory 7.46 GB of 8); L is measured only in the final run on the cloud machine (amendment 4)
- [x] P3-8: Design review (#28). A at S only; B and C as designed
- [x] P3-9: Tuning on seed 7 (#29). Logged in docs/tuning-log.md; every candidate frozen at 3bd8464

The shared pieces come first (protocol section 10: every candidate uses the same loaders). Each candidate starts with a design doc; A and B have an open question to settle there before anything is built at L. Measurement on seed 42 is Phase 5.

## Phase 4 tasks

- [x] P4-1: Accuracy protocol, frozen before fitting (#30). `docs/accuracy-protocol.md`, frozen 2026-12-16
- [x] P4-2: Accuracy evaluator (#31). `stats/`, `docs/statistical-promise.md`
- [x] P4-3: Estimators, tuned on seed 7 (#32). G, H, S; configurations frozen in `docs/statistical-promise.md`
- [x] P4-4: Statistical dataset: rate tables with learned transit (#33). Rows +0.3–0.6%, 0 mismatches at S, M, L
- [x] P4-5: Same query path on the statistical dataset (#34). C-rust and C-go 5,000/5,000 on M-7-stat-H, unchanged; same speed
- [x] P4-6: Final accuracy on the May holdout of seed 42, M and L (#35). H wins: L 91.1% on time, 8.09 days (table 70.3%, 7.22); equal to the ceiling

## Phase 5 tasks

- [x] P5-1: Final measurement on seed 42, on an AWS m7g.4xlarge (amendment 4). Nine runs, all at commit f6bba5e
- [x] P5-2: Results in docs/results.md. C-rust wins: it passes at L with 800 req/s and uses 1.66 GB, against C-go's 3.21 GB. B fails on memory at M (8.01 GB) and at L (17 GB, p99 217 ms). A fails at S

Phase 4 (statistical promise) ran after Phase 5. Its query path is the same table, and #34 confirmed it doesn't change these results (protocol section 11).

## Phase 6 tasks: listings from the shop's search

- [x] P6-1: Search protocol, frozen before building (#36). `docs/search-protocol.md` (frozen 2026-12-16); design measurement and prototype in `docs/search-window.md`
- [x] P6-2: Synthetic search queries in the generator (#37). `generator/src/promise_gen/search.py`, data card section "Search queries"
- [x] P6-3: Search stand-in, interface and oracle (#38). `harness/src/promise_harness/search_standin.py`, `search` in `/listing` (candidate-interface.md), golden cases as searches
- [x] P6-4: Search workloads and expected answers (#39)
- [x] P6-5: Candidate P: eligible sets pushed to the search as bitmaps (#40). `candidates/p/`, design reviewed 2026-12-17
- [x] P6-6: Tuning P on seed 7 (#41). One change kept (per-SKU tier entries in parallel); frozen at the commit in `docs/tuning-log.md`
- [x] P6-7: Final measurement and report (#42). P passes M, fails L; W fails M (p99 3.07 s at 25 req/s)
- [x] P6-8: Reference W: search results in windows of 1,000 (#43). `candidates/w/`; measured at M in #42

Decided with André on 2026-12-16. The search is a given (an OpenSearch stand-in with query tokens, no text), and the project doesn't build one. Windows of results handed to the promise fail on strict filters (a million results → 1,000 rounds, measured). So the promise pushes its eligible set to the search as Roaring bitmaps instead, with the exact semantics of spec section 8.

## Phase 7 tasks: delivery areas as H3 cells

Radius and polygon delivery areas (same day, quick commerce) with a geographic key instead of postal ranges. The answer stays exact: H3 cells are an index, and a point in a cell that crosses an area's edge is tested on the shape.

- [x] P7-1: Geo protocol, frozen before building (#44). `docs/geo-protocol.md` (frozen 2026-12-17)
- [x] P7-2: Drawn delivery areas in the generator (#45). `generator/src/promise_gen/geo.py`, `geo_*` files, data card section "Drawn areas"
- [x] P7-3: Spec, reference and oracle for drawn areas (#46). Domain section 11, `promise_ref.drawn`, `golden/geo/` (17 cases), batch oracle with points
- [x] P7-4: Geo workloads and expected answers (#47). `--geo` in `workload`, `expected`, `check`, `run`; area probes in W2
- [x] P7-5: Rust library: drawn areas and the exact point test (#48). `lib/rust/src/geo.rs`, `Dataset::load_geo`, `Table::add_drawn`
- [x] P7-6: Candidate H: zones keyed by H3 cell (#49). `candidates/h/`, design reviewed 2026-12-17
- [x] P7-7: Reference X: exact shape tests per query (#50). `candidates/x/`
- [x] P7-8: Tuning H on seed 7 (#51). Nothing changed: res 9; H and X equal within noise; frozen in `docs/tuning-log.md`
- [ ] P7-9: Final measurement and report (#52)

## Open questions

- Pickup points are left out for now.
- Delivery areas drawn as a radius or polygon: now Phase 7.
- How to compare deterministic and statistical promises for accuracy, not only speed: `docs/accuracy-protocol.md` (#30).
