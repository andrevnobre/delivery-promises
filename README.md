# delivery-promises

A study project: what is the fastest way to answer "can this product reach this postal code, and by when?" for millions of products and every region of a country, fast enough to filter and sort product listings and search results?

The core is country-agnostic; Brazil is the first country, with fully synthetic data.

## The problem

Big e-commerce platforms let shoppers enter a postal code and then only show products that can be delivered there, or sort by fastest delivery. Some estimate dates from carrier tables, others learn them from past shipments.

The naive version is a matrix of products × postal codes. Brazil has around a million postal codes and a large catalog has millions of SKUs, so that matrix is never going to fit. The answer depends on things that change at very different speeds: stock moves every minute, carrier rate tables change every few weeks, the map of postal codes almost never changes.

This repo tries a few ways to split the problem along those lines, implements them, and measures them against each other under criteria written down before any results.

## What's in scope

- Filtering and sorting product lists and search results by delivery promise for one postal code.
- Two kinds of promise: deterministic (carrier tables + business-day calendar) and statistical (learned from delivery history).
- Cart quotes and checkout are out of scope.

## Status

Phases 0 and 1 are done: domain spec, a slow and correct reference implementation, golden cases, postal zones, and a generator for synthetic Brazil-sized datasets (up to 10M SKUs, 15M rate rows, 29M stock rows, 5M past shipments). Phase 2 is done too: a pre-registered benchmark protocol ([docs/benchmark-protocol.md](docs/benchmark-protocol.md)), the candidate interface, workloads, an open-loop load generator, a correctness checker backed by the oracle at every scale, and one command that runs a candidate through it all ([docs/running.md](docs/running.md)). Phase 3 built four candidates. Phase 5 measured them on held-out data. **The bitmap sidecar in Rust (C-rust) won**: it passes every gate at 10M SKUs with p99 5.5 ms at 100 req/s and 1.66 GB of memory. Both OpenSearch designs failed. Short version: [docs/announcement.md](docs/announcement.md). Full report: [docs/results.md](docs/results.md). See also [PLAN.md](PLAN.md) and [docs/data-card.md](docs/data-card.md).

Phase 4 learned the promise from past shipments instead of the carrier tables, under rules frozen before fitting ([docs/accuracy-protocol.md](docs/accuracy-protocol.md)). On held-out shipments, the tables' promise is kept 70% of the time. **A simple back-off by route (municipality → state → service) keeps it 91% of the time**, for a mean promise 0.9 days longer, and matches an estimator that knows the true route effects. It goes into the same rate table, so the query path and its speed don't change. Details: [docs/statistical-promise.md](docs/statistical-promise.md), results in [docs/results.md](docs/results.md#phase-4-the-statistical-promise).

Phase 6 filters search results by delivery promise. The search is given (an OpenSearch stand-in), so candidate P pushes each query's delivery tiers into it as Roaring bitmaps. **It passes at 1M SKUs (p99 44.6 ms at 100 req/s) and fails at 10M**: the bitmaps cover the whole catalog, 6.7 MB per request, and the search can't take them under load. The plain alternative, reading the matches in windows of 1,000 (reference W), already fails at 1M SKUs: p99 3.07 s at 25 req/s. Results in [docs/results.md](docs/results.md#phase-6-search-with-a-delivery-filter).

Phase 7 adds delivery areas drawn on the map, such as a dark store's rings, with a point on the query. **Both designs pass at 10M SKUs with the same speed as C-rust** (800 req/s, p99 about 6.2 ms at 100 req/s, area changes seen within 0.02 s). H indexes the areas by H3 cell and runs 5 times fewer exact shape tests than X, a plain bounding-box grid, but that doesn't make it faster, and it starts 4 s slower. The plain grid is enough here. Results in [docs/results.md](docs/results.md#phase-7-drawn-delivery-areas).

## License

Apache-2.0
