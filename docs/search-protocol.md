# Search protocol (Phase 6)

> **Status: DRAFT**, awaiting approval. Once it's approved, this file is frozen before any Phase 6 candidate is measured, the same way as [`benchmark-protocol.md`](benchmark-protocol.md). After that, changes go in as dated amendments at the end of this file. Results measured before an amendment are kept and reported.

Everything not stated here follows the benchmark protocol, as amended. Section numbers in brackets point to it.

## 1. Question

Shops already have a search engine, and the delivery promise isn't going to replace it. When a listing comes from a search, not a category, and the two run in **separate systems**, how fast can the listing page be filtered and sorted by delivery promise, with the exact page, `total` and `tier_counts` of [spec section 8]?

The design measurement in [`search-window.md`](search-window.md) ruled out the obvious direction. If the search hands its results to the promise in windows of 1,000, a strict filter on a broad search has to read every result: 1,000 rounds for a million matches. This protocol measures the reverse direction: **the promise hands the search the set of eligible SKUs, and the search filters with it.**

## 2. The search is a given

This project doesn't build a search engine. The shop's search is a **stand-in**, built by the harness, the same for every candidate, and never changed by a candidate:

- **OpenSearch** 3.10.1, single node in Docker, with a fixed heap of **4 GB at M and 8 GB at L**.
- One document per SKU: its number, its relevance rank and the **query tokens** it matches. There's no text. A query is one token (`q-000123`), and its result set is fixed by the dataset (section 4).
- Candidates get the search's URL. They may add their **own** indexes to it, such as stored bitmaps, but not change the search index or the heap.

## 3. Semantics

Exactly [spec section 8], with `skus` = the SKUs matching the query token, in relevance-rank order. No window and no approximation: `total` and `tier_counts` are exact, and `fastest` sorts over every match. The oracle is the existing listing applied to that set, so correctness is 100% as before.

## 4. Data

New in the generator (#37), on the existing datasets:

- **Queries.** 2,000 query tokens per dataset. Result set sizes are log-uniform from 10 SKUs up to 10% of the catalog (100,000 at M, 1,000,000 at L).
- **Two kinds, half each.** **Clustered**: a random subset of a few categories, drawn by category traffic. **Scattered**: SKUs drawn across the whole catalog by popularity.
- **Traffic over queries**: Zipf (1 / rank), with rank independent of size, so broad and narrow queries are both common.
- Seed 7 for tuning, seed 42 measured once [3]. M and L are measured.

At L that's on the order of 10⁸ (SKU, token) pairs, about 17 tokens per document on average.

## 5. Candidates

| | Design | Gated |
|---|---|---|
| **P** (push) | C-rust (as frozen in Phase 5) computes, for the query's zone, `now` and `methods`, the cumulative tier sets of eligible SKUs as Roaring bitmaps, and asks the search for the page with them as filters (as in the prototype: `terms` with `value_type: bitmap`, `function_score` for `fastest`, `post_filter` for `max_tier`, a `filters` aggregation for `tier_counts`). Whether bitmaps travel inline or stored in the search, and how they're cached and kept fresh, is P's design (#40). It also has a shortcut: if no SKU can qualify (no location with stock reaches the zone in time), it answers without calling the search. | yes |
| **W** (windows) | C-rust asks the search for matches 1,000 at a time in relevance order and applies the promise itself, until the page is full and every match has been read (exact `total`, `tier_counts`, `fastest`). | no: a reference, measured at M only, to put a number on the loop |

## 6. Workloads

As in [4], with the category replaced by a query token drawn by traffic. W2 freshness probes use queries that hold the probed SKU. W4 times the candidate's build only. The search stand-in is built once beforehand and isn't part of W4.

## 7. Metrics

Everything in [6], plus:

| Metric | Reported as |
|---|---|
| Calls to the search per query | p50, p99 |
| Bytes sent to and from the search per query | p50, p99 |
| Time inside the search | p50, p99 of the candidate's calls |
| Queries answered by the shortcut | share |
| Search memory | RSS of the OpenSearch container, with and without the candidate's own indexes |

## 8. Gates

Those of [7], with one change in what memory counts:

- p99 at 100 req/s ≤ 50 ms (M), ≤ 100 ms (L), **end to end**, search calls included;
- freshness p99 ≤ 5 s / ≤ 10 s;
- rate change propagation ≤ 2 min / ≤ 10 min;
- **memory: the candidate's processes ≤ 8 GB / ≤ 16 GB, plus whatever its own indexes add to the search's memory over the stand-in alone.** The stand-in's own footprint is the shop's existing cost, reported but not gated;
- correctness 100% [5]: golden cases for search queries, 5,000 queries at M against the oracle, 2,000 at L against the batch oracle.

## 9. Outcome

P passes or fails at M and at L, with its highest passing rate. W is reported beside it at M. The reference for "no search at all" is C-rust's category result from Phase 5.

## 10. Environment and fairness

As in [9] and [10]: the final run on seed 42 on an AWS m7g.4xlarge (amendment 4), one tuning session on seed 7 logged in `docs/tuning-log.md`, and a design review of P by André before measurement.

## 11. Out of scope

- Text, relevance scoring, synonyms: the search is a given (section 2).
- Search engines other than OpenSearch. The approach needs a filter by a set of ids, which others offer in other forms; that's noted, not measured.
- Catalog changes during a run.

## Amendments

None yet.
