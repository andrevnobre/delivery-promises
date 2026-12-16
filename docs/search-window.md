# Search results and the delivery promise: how often a window isn't enough

A design measurement for Phase 6, before its protocol. No search is built. The question: if the shop's search hands its results to the delivery promise 1,000 at a time, in relevance order, how many rounds does a filtered page need?

`uv run python -m promise_harness.search_window M --seed 7 --samples 20 --sets 3` (in `harness/`):

- 20 (postal code, `now`) pairs sampled from the M-7 correctness queries; the batch oracle gives every SKU's best tier there, overall and for express or same day;
- result sets of 1,000 to 1,000,000 SKUs, in relevance order, of two kinds: **scattered** (drawn uniformly from the catalog, like a broad text query) and **clustered** (whole categories, like a query that hits a few related ones); 3 per size, kind and sample;
- the loop: ask for 1,000 more until page 1 has 48 eligible SKUs or the results run out.

Raw output: `data/search-window-M-7.json` (not committed, as with all of `data/`).

## Results (M-7, scattered; clustered is the same within a round)

| Result set | Filter | Eligible SKUs | Page 1 full after 1 window | Rounds, median | Rounds, p90 |
|---:|---|---:|---:|---:|---:|
| any | none | 93% | 100% | 1 | 1 |
| any | express or same day | 76% | 100% | 1 | 1 |
| 10,000 | `max_tier` 2 | 27% | 90% | 1 | 2 |
| 1,000,000 | `max_tier` 2 | 27% | 90% | 1 | 101 |
| 10,000 | `max_tier` 1 | 4.5% | 45% | 10 | 10 |
| 1,000,000 | `max_tier` 1 | 4.5% | 45% | 1,000 | 1,000 |
| 10,000 | `max_tier` 0 | 0.8% | 10% | 10 | 10 |
| 1,000,000 | `max_tier` 0 | 0.8% | 10% | 1,000 | 1,000 |

## What it says

- **Without a filter, one window is always enough.** Nine in ten SKUs are deliverable somewhere, so 1,000 results hold a full page.
- **With a strict filter, the loop doesn't take a few rounds: it reads everything.** Eligibility for "today" or "tomorrow" is decided mostly by the **zone**, not by the SKU. In 9 of 10 (postal code, `now`) pairs, fewer than 48 SKUs in the whole catalog qualify for `max_tier` 0, because no location reaches that zone the same day. The loop then walks the entire result set to prove the page can't be filled: 1,000 rounds for a million results. In the other pairs, one or two rounds are enough. There's almost nothing in between.
- **The promise side knows this up front.** "No location with stock reaches this zone within 1 day" is a lookup in the promise table, before any search result is read. A sidecar can answer those queries with an empty page and no rounds at all. But that only covers the case where nothing qualifies. It doesn't help when a few hundred SKUs qualify, scattered through a million results.
- **`fastest` sorting and exact totals have the same problem** without any filter: both need every result.

So handing search results to the promise in windows works for unfiltered listings and fails for strict filters on broad queries. The exceptions are the queries the zone rules out entirely. The direction that avoids the loop is the reverse: the promise hands the search its set of eligible SKUs, and the search filters with it.
