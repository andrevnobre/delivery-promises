# B: query-time expansion on OpenSearch

Candidate B from the protocol (section 2): "each product document carries its locations with stock; the query turns the postal code into 'locations that reach this zone within X days' and filters on that". OpenSearch 3.10.1, single node in Docker, with heap per protocol section 9. A Go service on `lib/go` implements the interface.

The design is reviewed in #28, before tuning (#29).

## Documents

One document per SKU, `_id` = SKU id:

| Field | Type | |
|---|---|---|
| `cat` | keyword | category |
| `rank` | integer | position in the category by relevance (0 = most relevant) |
| `locs` | keyword, multi | locations with stock ≥ 1 |
| `w0` … `w7` | integer | billable weight with each service's cubic divisor |

The documents carry **billable weights, not weight classes**. Weight classes come from the rate tables' band edges, so they change when a table changes. With raw weights, the band test moves into the query, and a rate table change touches only the service's in-memory promise table. The protocol asks for exactly that: no reindex.

## The open question: a minimum over locations, as filters

A SKU's best tier is a minimum over its stocked locations, and the services and bands that hold its weight. Per query, the service builds, from the promise table at the query's zone and `now`:

> for each tier *t*, each service *s* (of an allowed method) and each band *p*: the locations whose best offer for band *p* of service *s* at the zone has tier exactly *t*.

A document has best tier ≤ *t* when it has a stocked location in one of those sets, at a level ≤ *t*, for a band that holds its weight. The query is:

- a `dis_max` over the tiers, each a `constant_score` with boost `11 − t`. `dis_max` takes the maximum, so **a document scores 11 − (its best tier)**, or 0 when nothing delivers.
- Inside a tier, one clause per (service, set of locations): (`terms` on `cl`) ∧ (`range` on `w<s>` over the bands that set has, contiguous bands merged into one range). `cl` holds `<category>|<location>` per stocked location, so its postings hold only the category's documents. Grouping by location set cuts the clauses at M from ~104 to ~22 per query.

That score answers every question:

- **`tier_counts`**: a `histogram` aggregation on `_score` over the category (search 1, `size: 0`, `track_total_hits` for the category's size).
- **`total`**: from search 1. Unfiltered, the category's size. With `max_tier` or `methods`, the sum of `tier_counts` up to `max_tier`. The methods filter is already in the sets, because services of other methods are left out.
- **The page** (search 2, `track_total_hits: false`):
  - fastest: the score query, `min_score` = 11 − `max_tier` − ½ when filtered, sorted by `_score` descending, then `rank`;
  - relevance, filtered: the tiers up to `max_tier` as a plain filter (no scoring), sorted by `rank`;
  - relevance, unfiltered: the category alone, sorted by `rank`.

  The index is sorted by (`cat`, `rank`), so a search sorted by `rank` without a total stops at the page's end.

Both searches go in one `_msearch`. The page's items (tier and price per method) are computed by the service from each hit's `locs`, with the same promise table.

**How big the filters get**, over 500 correctness queries (`PROMISE_SCALE=<scale> go test -run FilterSizes`):

| | S | M | L |
|---|---:|---:|---:|
| Location ids in the query, p50 / max | 81 / 84 | 608 / 656 | 5,230 / 5,819 |
| (tier, service, band) clauses, p50 / max | 52 / 78 | 108 / 148 | 122 / 167 |
| Score query JSON, p50 / max | 5.7 / 8.0 KB | 16.7 / 20.6 KB | 74 / 84 KB |

With 500 locations, the filters stay well under OpenSearch's limits (65,536 terms per `terms` query, 1,024 clauses per `bool` by default).

## Updates

- **Stock event** → one scripted `_bulk` update per event (a stored painless script adds or removes the location from `locs` and `cl`), in order. It's visible after the next refresh (`refresh_interval: 1s`).
- **Rate table change** → the service reads and validates the file, builds a new promise table, and swaps it. No reindex.

## Measured so far (Apple M3 Pro; quick runs)

| | S | M |
|---|---:|---:|
| Golden / correctness sample | 32/32, 500/500 and 200/200 | 32/32, 200/200 |
| p99 at 100 req/s | 22 ms | – (p99 219 ms already at 25 req/s) |
| Freshness p99 | 1.4 s | 9.9 s (gate 5 s) |
| Rate change propagation | 0.8 s | 2.5 s |
| Cold start to first correct answer | 9.9 s | 26 s |
| Memory (OpenSearch container + service) | 2.7 GB | 7.3 GB (gate 8 GB) |

The M quick run shared the machine with a full C-go run, so its latency is pessimistic, but not by 10×. B is correct and fresh enough at S, and too slow at M as built.

## After tuning (#29, seed 7)

The profile API showed the time in `dis_max` advancing its sub-clauses for every document of the category, and the `terms` on `locs` walking postings over the whole index. Three changes, logged in [docs/tuning-log.md](../../docs/tuning-log.md): the `cl` field, clauses grouped by location set, and a page search that scores only when it sorts by tier. Quick run on M-7, quiet machine:

| | Before | After |
|---|---:|---:|
| p99 at 100 req/s | 144 ms | 16.5 ms |
| Freshness p99 | 9.9 s | 2.2 s |
| Rate change propagation | 3.3 s | 1.3 s |
| Memory | 7.5 GB | 7.5 GB |
| Correctness | 200/200 | 200/200, and 5000/5000 with `check` |

B now passes every M gate on seed 7. At L the heap is 12 GB. Docker Desktop on this machine has 8.3 GB, so its memory limit has to be raised before any L run of A or B.
