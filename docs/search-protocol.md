# Search protocol (Phase 6)

> **Status: DRAFT**, awaiting approval. Once it's approved, this file is frozen before any Phase 6 candidate is measured, the same way as [`benchmark-protocol.md`](benchmark-protocol.md). After that, changes go in as dated amendments at the end of this file. Results measured before an amendment are kept and reported.

Everything not stated here follows the benchmark protocol, as amended. Section numbers in brackets point to it.

## 1. Question

Shoppers search with words, not categories. A text query can match a few SKUs or millions. How fast can a listing page answer a text query with delivery-promise filtering and sorting, when the text search and the promise run in **two separate systems**?

The benchmark protocol replaced text search with categories, so that it measured only the promise. This protocol adds the text search back.

## 2. Semantics

**Match.** The tokenizer lowercases the text and splits it on anything that isn't a letter or a digit, with no stemming and no stop words. It's the same for the title and the query. A SKU matches when its title contains **every** query term (boolean AND).

**Order.** Matches are ordered by the existing integer relevance rank (data card, "Categories and relevance"). The rank is unique, so there are no ties. Text relevance scores such as BM25 are out of scope, because two engines don't give the same scores and correctness would stop being checkable.

**Window.** Only the first **K = 1,000** matches by relevance are considered. Filters (`max_tier`, `methods`), `fastest` sorting, pagination and `tier_counts` all apply inside that window, exactly as [spec section 8] defines them for a category:

- if the query matches K SKUs or fewer, the answer is exact over all matches;
- if it matches more than K, `total` and `tier_counts` count only the window, and the response carries `"total_is_lower_bound": true`.

This is the usual "rerank window" of search engines. It's deterministic, so the oracle computes the same window and correctness stays at 100%. What the window costs (deliverable SKUs left out) is measured, not gated (section 6).

## 3. Candidate

**S1: OpenSearch for text, plus the C-rust sidecar.**

- OpenSearch indexes titles and relevance only: no stock, no locations, no promise data. It returns the ids of the top K matches by relevance.
- The sidecar is C-rust as frozen in Phase 5, extended to take a text query. It sends the query to OpenSearch, applies the promise to the window as it does to a category, and answers.
- Stock events and rate changes stay in the sidecar only. OpenSearch never changes during a run, because the catalog doesn't change.

**Reference, reported but not gated:** C-rust on the category workload of the benchmark (Phase 5 results). The gap between the two is the cost of the text search and of the second system.

## 4. Data

- **Titles:** new in the generator (#37). One title per product, shared by its variants. Each category has its own vocabulary with Zipf word frequencies, plus words shared across categories, and brands. Term frequencies are tuned so match sets range from a handful of SKUs to more than a million at L, so the window matters.
- **Seeds** as in [3]: seed 7 for tuning, seed 42 measured once. M and L are measured; S is for development only.

## 5. Workloads

### W1. Text listing queries

Everything as in [4], except the category is replaced with a text query:

| Parameter | Distribution |
|---|---|
| Query | Terms drawn from the title of a SKU picked by traffic (Zipf over categories, then by relevance within the category): 1 term 40%, 2 terms 40%, 3 terms 20%. Plus 2% of queries with a term that matches nothing |
| Postal code, `now`, filters, sort | as in [4], with amendment 1 |
| Page | 48 items. Page 1: 80% · pages 2–5: 15% · pages 6–20: 5%. Page 20 ends at item 960, inside the window |

Open loop, the clock moves, and the same ladder of offered rates [4, 9].

### W2, W3, W4

As in [4]. The probes use text queries whose window holds the probed SKU. W4 includes indexing titles in OpenSearch and the sidecar's own build, timed until the first correct answer.

## 6. Metrics

Everything in [6], plus:

| Metric | Workload | Reported as |
|---|---|---|
| Transfer to and from the search engine | W1 | bytes and round trips per query: p50, p99 |
| Time inside the search engine | W1 | p50, p99 of the sidecar's calls to OpenSearch |
| Window loss | correctness queries | per filter: share of the queries' deliverable SKUs (over **all** matches) that fall outside the window, and share of queries whose page 1 isn't full while matches outside the window would fill it |
| Match set sizes | correctness queries | distribution, to show how often the window applies |

Window loss is computed by the oracle with no window. It describes the semantics, not the candidate.

## 7. Gates

Those of [7], unchanged: p99 at 100 req/s ≤ 50 ms (M) and ≤ 100 ms (L); freshness p99 ≤ 5 s / ≤ 10 s; rate change propagation ≤ 2 min / ≤ 10 min; steady-state memory ≤ 8 GB / ≤ 16 GB, with OpenSearch and Docker counted; correctness 100%.

**OpenSearch heap** is a tuning parameter. It's chosen on seed 7 and frozen with the rest. The index holds only titles, so it should need far less than the 6 / 12 GB that B used.

## 8. Outcome

There is one candidate, so there's no winner. The result is **pass or fail at M and at L**, with the highest offered rate that passes, and the gap to the C-rust category reference.

## 9. Correctness

As in [5], with the oracle implementing section 2:

- golden text cases written by hand (#38), all of which must pass;
- **M**: 5,000 sampled W1 queries equal to the oracle;
- **L**: 2,000 sampled queries equal to the batch oracle (amendment 2);
- answers after the W2 lag and the W3 propagation, correct for the new state.

## 10. Environment and fairness

- **Environment** as in [9]: the final measurement on seed 42 runs on an AWS m7g.4xlarge (amendment 4), with OpenSearch in Docker.
- **Fairness** as in [10]: one working session of tuning on seed 7, logged in `docs/tuning-log.md`, and a design review by André before measurement.

## 11. Out of scope

- Text relevance scoring, synonyms, spelling correction, stemming.
- Exact totals above the window (decided 2026-12-16: the window replaces them).
- Facets other than `tier_counts`.
- Catalog changes during a run (new products, title edits).

## Amendments

None yet.
