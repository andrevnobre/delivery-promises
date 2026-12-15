# A: fully materialized, and why it doesn't fit

Candidate A from the protocol (section 2): "each product document carries its tier per zone (or per zone and slot); the search engine filters and sorts on it". Issue #26 asks for the options and their index size at S and M, before building at L.

**Status: not built. A decision is needed in the design review (#28).** The numbers below show that no exact per-document materialization fits in OpenSearch at M, let alone L.

## What a document would have to carry

A tier depends on the SKU's stocked locations and weight class (per document), and on the destination zone, the method, and `now`. The run's clock covers one simulated day (every `now` in every workload falls between Monday 08:00 and Tuesday 07:59). Inside that day, `now` matters only through each location's start day and each destination's "today". Those change at cutoffs and midnights, which gives the **slots** of the day.

Measured with `go run ./sizes <dataset>`, which samples 300 stocked SKUs and computes their exact tier for every slot, zone and method with `lib/go`:

| | S | M |
|---|---:|---:|
| Slots in the run's day | 8 | 12 |
| Zones | 6,466 | 6,663 |
| SKUs with stock | 9,445 | 943,659 |
| **Per SKU**: (slot, zone, method) cells | 155,184 | 239,868 |
| Per SKU: deliverable cells (one tier token each) | 91,037 | 144,031 |
| Per SKU: postal key ranges of constant tier (per slot and method) | 12,989 | 19,110 |
| **Whole catalog**: tier tokens | 8.6 × 10⁸ | 1.4 × 10¹¹ |
| Whole catalog: key ranges | 1.2 × 10⁸ | 1.8 × 10¹⁰ |
| Distinct stock profiles (stocked locations, weight class) | 185 | 129,620 |
| Per profile instead of per SKU: tokens / ranges | 1.7 × 10⁷ / 2.4 × 10⁶ | 1.9 × 10¹⁰ / 2.5 × 10⁹ |

An inverted index costs at least a few bytes per token, and a range field costs more per range. 1.4 × 10¹¹ tokens at M is hundreds of gigabytes against a memory gate of 8 GB (16 GB at L). Even the tightest exact encoding, the ranges, is 10¹⁰ at M.

## Options

1. **Tier per (slot, zone, method) as tokens on each document.** This is the protocol's wording, taken literally. 1.4 × 10¹¹ tokens at M. Doesn't fit.
2. **Integer range fields:** for each slot, method and tier, the postal key ranges where the document has that tier. A query is a `term` on the range field with the query's key. It's exact. 1.8 × 10¹⁰ ranges at M. Doesn't fit.
3. **Only the current slot, re-materialized at each slot change.** That divides by 12 and still doesn't fit (10¹⁰ tokens at M). Worse, the run crosses 12 slots in 6 minutes, so 10⁶ documents would have to be reindexed every 30 seconds.
4. **Coarser destinations** (state instead of zone, or zones merged by region). It fits, but it isn't exact. The correctness gate is 100%, so A fails by design.
5. **Materialize per stock profile instead of per document.** A profile index holds the ranges of option 2, and products refer to it by `profile` id (a `join` or a `terms` lookup). There are 130 k profiles at M, which is still 2.5 × 10⁹ ranges, and profiles multiply with the number of locations at L. A query would also resolve "profiles with tier ≤ t" first, which is query-time expansion (B) with extra steps.

## What I'd propose

A, as defined in the protocol, can't be built at M or L. The benchmark can still use that result. **"Materialize the promise on each document" is the first thing a team tries, and these numbers show why it can't work in Brazil**: the zone × slot × method space per document is 10⁵, before multiplying by the catalog.

Options for the decision in #28:

- **(a) Report A as infeasible, with this table, and drop it from the measured runs.** This needs a protocol amendment, since section 2 lists A as a candidate.
- **(b) Build option 4 at S and M as "A, approximate"**, and report its correctness rate next to its speed. It fails the correctness gate by design, but it shows what the inexact shortcut buys. Also an amendment: a candidate that can't pass a gate.
- **(c) Build option 2 at S only**, where it fits (1.2 × 10⁸ ranges). That shows the cost of exact materialization on a small catalog, and how fast it grows.

My recommendation is **(a) plus (c)**: the measured S run makes the growth concrete, and the table explains why M and L have no A.
