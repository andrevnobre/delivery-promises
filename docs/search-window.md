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

## Prototype: the search filters with the promise's bitmap

Can a search engine take the eligible set as a filter, and still give the exact page, total, `fastest` order and `tier_counts` of spec section 8? Checked on OpenSearch 3.10.1 (Docker, 2 GB heap, Apple M3 Pro), with 1,000,000 documents holding only a SKU number, its relevance rank and synthetic query tokens (no text). The script is in [`prototypes/opensearch_bitmap.py`](prototypes/opensearch_bitmap.py) (inline part). Every answer was compared with the same computation done directly on the bitmaps, and all were equal.

| What | How | Result |
|---|---|---|
| Filter by eligible set | `terms` on the SKU number with `value_type: bitmap`, a serialized Roaring bitmap in base64 | Correct page and exact total |
| Bitmap size | Scattered ids in 1 M: 1 k → 3 KB, 50 k → 131 KB, 270 k and 900 k → ~170 KB (Roaring switches to dense containers) | Bounded by about N / 6 bytes |
| Stored bitmap | The bitmap in a `binary` field of another index, referenced by a terms lookup (`index`, `id`, `path`) | Same answers; storing one took 15–26 ms |
| `fastest` order | `function_score` with one filter per cumulative tier set (≤ 0, ≤ 1, …), weight 1, summed: the score is the number of sets that hold the SKU, so a lower tier scores higher; then relevance rank | Correct page |
| `tier_counts` ignoring `max_tier` | `max_tier` as `post_filter`; a `filters` aggregation over the cumulative tier sets | Correct counts |

Latency of one query, median of 7, five cumulative tier sets, sorted by `fastest` with counts: 18 ms when the search matches 100,000 SKUs, 92 ms when it matches all 1,000,000 (58 ms with `max_tier` 1). Sorted by relevance with counts, all 1,000,000: 32 ms. A broad search is the expensive case, and the full spec needs 11 tier sets, not 5. These are single-query numbers on a laptop, only to see that the approach works. The benchmark measures it properly.
