# C-go: a bitmap sidecar in Go

Candidate C from the protocol (section 2): "a separate service holding bitmaps (stock per location, locations serving each zone by tier) answers for the candidate SKUs". This is the Go version. C-rust (#25) follows the same design.

The design is reviewed in #28, before tuning (#29).

## What it holds

| Structure | Built from | Changes on |
|---|---|---|
| Promise table (`lib/go`): zones, rate views, weight classes, date cache | rate rows, calendars | rate table change: rebuilt, swapped whole |
| **Positions**: SKUs renumbered by (category, relevance descending). A category is a contiguous range of positions | catalog | never |
| **Stock bitmaps**: one roaring bitmap per location, holding the positions with stock ≥ 1 | stock | stock events, in place |
| Weight class per position | catalog + band edges | rate table change (it's part of the swapped view) |
| Quantities per SKU (`lib/go` `Stock`) | stock | stock events; used only to build the page's items |

## A query

1. **Slice** of the promise table for the query's zone and `now` (E in docs/promise-table.md). For each (location, weight class), keep the best tier over the methods the query shows. Mark the locations that reach the zone at all. At L that's 500 × 18 cells, computed per query from the cached date chain.
2. **Scatter** over the category's range. For each location that reaches the zone, iterate its bitmap from the category's first position to its last. For each position, `best[p] = min(best[p], tier[location][class[p]])`. The work is the number of (SKU, location) pairs with stock in the category. Because the range is contiguous, the bitmap iterator jumps straight to it (`AdvanceIfNeeded`).
3. **Count and page** in one pass over `best`, which is already in relevance order. `tier_counts` and `total` are exact over the whole category. `fastest` is a counting sort over 12 ranks, which keeps relevance order within a tier.
4. **Items** for the page only, from the per-SKU quantities and the same slice.

Steps 1 and 2 are the "locations serving the zone by tier" and "stock per location" bitmaps from the protocol. Here the per-tier location sets are a 500 × 18 table instead of bitmaps, because they're rebuilt for every query.

## Updates

- **Stock events** are validated as a batch (`lib/go` `ParseEvents`), then applied to the bitmaps and the quantities under one write lock. Queries hold the read lock, so a query never sees the two disagree. A bit flips only when a quantity crosses between 0 and 1. A write waits for in-flight queries, which take at most a few milliseconds.
- **Rate tables** (`POST /rate-tables`): the file is read and validated before answering, so an invalid file is a 400 and changes nothing. A new view (promise table and class per position) is built in the background and swapped with one atomic pointer store. A query loads the pointer once, so it never mixes old and new tables. Changes are serialized.

## Why not bitmaps for everything

The issue's sketch had a bitmap per (zone, slot, tier, method, weight class) for the locations, intersected with the stock bitmaps. Exact `tier_counts` need every SKU of the category's best tier anyway, so the work is "visit each stocked (SKU, location) pair once". A min-scatter does exactly that. Per-tier unions of location bitmaps would touch the same pairs up to 11 times, once per tier.

## Measured so far (Apple M3 Pro)

| | S | M | L |
|---|---:|---:|---:|
| Correctness queries equal to the expected answers | 500/500 | 5,000/5,000 | 2,000/2,000 |
| One query, one thread, no HTTP: p50 / p99 | 0.02 / 0.10 ms | 0.18 / 0.50 ms | 1.2 / 5.7 ms |
| Quick run, p99 at 100 req/s over HTTP | 2.5 ms | 5.2 ms | – |
| Quick run: freshness p99 / propagation | 0.1 s / 0.65 s | 0.1 s / 1.2 s | – |
| Cold start to the first correct answer | 0.2 s | 1.9 s | – |
| Memory (W1) | 0.06 GB | 0.41 GB | – |

For comparison, the plain scan in `lib/go` (SKU-major, stock ordered by SKU id) has a one-thread p99 of 26 ms at L. The bitmap version reads stock in category order, location by location, and that's where most of the 4.5× gain comes from.

## Open for tuning (#29)

- p99 over HTTP (5 ms at M) is ten times the engine's (0.5 ms). That points at allocation and GC (the JSON buffer and the page) or at the HTTP stack. Profile it under load first.
- Cache slices per (zone, slot). A slot is the set of start days and the destination's "today", constant between cutoffs.
- The page's items come from `lib/go` `Stock`, a second copy of the stock. Dropping it would save memory at L.
