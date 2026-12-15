# A: fully materialized, and why it doesn't fit

Candidate A from the protocol (section 2): "each product document carries its tier per zone (or per zone and slot); the search engine filters and sorts on it". Issue #26 asks for the options and their index size at S and M, before building at L.

**Status: built at S only (protocol amendment 3, approved in the design review, #28).** The numbers below show that no exact per-document materialization fits in OpenSearch at M, let alone L. At M and L, A is reported as infeasible with these numbers.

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

**Decided in #28: (a) plus (c).**

## The S build

Option 2, exact:

- **Documents.** One per SKU: `cat`, `rank`, `locs` (for the page's items, not indexed), and one `long_range` field per (slot, method, tier): `r<slot>_<method>_<tier>`, holding the postal key ranges where the SKU has that tier. That's 8 slots × 3 methods × 11 tiers = 264 range fields.
- **Materializing.** Ranges are computed per stock profile (stocked locations and weight class) and cached. Documents with the same profile share the computation, not the storage.
- **Query.** It's B's query with the expansion replaced by lookups. A `dis_max` over tiers of `term` queries on `r<slot>_<m>_<t>` with the query's postal key scores 11 − (best tier). Then `tier_counts`, `min_score` and the sorts work as in B.
- **Window.** The service materializes the run's day, the workload clock from docs/workloads.md, as `--window`. A query whose instant is in a slot it hasn't materialized adds that slot and rebuilds the index before answering. The golden cases fall on other days, so the first such query pays a full rebuild. On the 9-SKU golden dataset, that's instant. A real deployment would re-materialize ahead of time, every day.
- **Stock event.** The SKU's profile changes, so its whole document (all its ranges) is reindexed.
- **Rate table change.** Every profile changes, so a new index is materialized and swapped. SKUs changed by events during the rebuild are reindexed into the new index before the swap.

Measured at S (Apple M3 Pro):

| | |
|---|---:|
| Profiles materialized | 200 |
| Time to materialize and index 10,000 SKUs | 1 min 30 s |
| Index on disk | 4.0 GB (B at S: under 0.01 GB) |
| Correctness sample (500 queries) | 500/500 |
| Quick run: golden / correctness | 32/32 / 200/200 |
| Quick run: p99 | 172 ms already at 25 req/s (gate 50 ms at 100 req/s) |
| Quick run: freshness p99 | 16.4 s (gate 5 s): every event reindexes the whole document, about 400 KB of ranges |
| Quick run: rate change | not visible within W3's 15 minutes. Rematerializing took 15 min 20 s under load (1.5 min idle); queries meanwhile had p99 21 s |
| Cold start to the first correct answer | 93 s |
| Memory (container + service) | 4.4 GB |

So A is correct at S and fails every other gate, at 10,000 SKUs. The quick run shared the machine with a full C-go run, which makes the latencies pessimistic. It doesn't change the order of magnitude: each document carries about 13,000 ranges, and every change rewrites them.

