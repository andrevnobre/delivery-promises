# The promise table

What every fast candidate precomputes, and what's left for query time. Language-neutral: the Go and Rust libraries implement this page; `promise_ref/table.py` is the reference, and on the generated datasets its promises equal the oracle's (5,000 of 5,000 sampled at S and at M, plus every SKU × boundary keys × 140 instants on the golden dataset).

## Where `now` enters

Domain section 6 computes a delivery date in five steps. Only step 1 reads `now`:

> **start day** = today at the location (in its time zone) if that's a business day and the local time is before the cutoff; otherwise the next business day.

Steps 2 to 5 (handling, dispatch, transit, destination holidays) depend on the start day, the location, the service, the transit days, and the destination's holidays. The **tier** then reads `now` once more: days from today **at the destination** to the delivery date, capped at 10.

So a date can be precomputed per start day, and `now` resolves to:

- one **start day per location**, which changes only at that location's cutoff and local midnight. Over the 24 hours of a run, each location has two start days (before and after its cutoff; after midnight it's back before the cutoff of the day that was "next"). These instants are the **slot** boundaries;
- **today at the destination**, which changes at the destination's midnight.

## Three layers

| Layer | Key | Value | Changes when |
|---|---|---|---|
| **Zones** | postal key | zone id | a rate table's ranges change (never in the benchmark) |
| **R, rates** | (service, origin, zone) | weight bands: (weight_min, weight_max, price, transit days) | a rate table changes (W3) |
| **D, dates** | (location, start day, service, transit days, destination area class) | delivery date | the calendar changes; new start days as the clock moves |
| **E, entries** | (location, zone, weight class, start day) | per method: the best option's tuple (date, price, priority, location id, service id) | R or D change |

**Zones** are `zones.py`'s full zones: postal keys where every rate table offers the same bands (services restricted at the key left out) **and** the destination area has the same time zone and holidays. So a zone also fixes the destination's area class, which D needs.

**Weight class**: per service, where the SKU's billable weight (with that service's cubic divisor) falls among the service's band edges (every `weight_min` and `weight_max` of any of its rows). Position *p* means edges[p−1] < weight ≤ edges[p]. SKUs with the same tuple pick the same band in every table, so they behave identically. Variants share dimensions, and only a few combinations exist.

**E** is R joined with D: from location ℓ, at zone z, for weight class w and start day s, take every service with bands at (service, ℓ, z), the band that holds w, its date from D, and keep the smallest section 7 tuple per method.

## A promise from the table

For a SKU, a postal key and `now`:

1. zone = zone of the key; weight class = the SKU's;
2. for each location with stock ≥ 1: its start day at `now`; look up E(ℓ, zone, class, start day);
3. per method, the smallest tuple over those locations;
4. tier = (date − today at the destination), capped at 10.

Step 3 uses the same tuple as the oracle, so tie-breaks are the oracle's by construction.

## Sizes

Measured with the reference on seed 42 (`sizes()`); "per day" counts two start days per location.

| | S | M | L (estimate) |
|---|---:|---:|---:|
| Locations | 5 | 50 | 500 |
| Zones (postal intervals) | 6,466 (7,196) | 6,663 (7,254) | ~7,000 |
| Destination area classes | 5,429 | 5,429 | 5,429 |
| Weight classes | 16 | 18 | ~18 |
| R: (service, origin, zone) cells / bands | 103 k / 518 k | 759 k / 4.1 M | ~7 M / ~36 M |
| D: dates per day | 177 k | 1.3 M | ~12 M |
| E: (location, zone, class) cells | 503 k | 5.1 M | ~50 M |
| E per day (× 2 start days) | 1.0 M | 10.2 M | ~100 M |
| Reference build (zones + R) | 0.3 s | 2.7 s | – |

L is estimated by scaling M with the rate rows (×8.7) and locations (×10). The Go library (`lib/go`) builds the same zones at L: 6,663 zones, 7,254 intervals and 18 weight classes, unchanged from M. A rate table only adds origins, never new boundaries. The weight classes don't grow with scale: they come from the band edges, not the catalog.

## What it means for each candidate

- **Per query, one zone.** A query touches one zone and one `now`. From E it needs at most locations × weight classes × 1 start day: 900 cells at M, 9,000 at L. That's small enough to compute on the fly from R and D per query, or to keep fully materialized per day (E at L is ~100 M cells, a few GB). Candidates can choose.
- **Per SKU, very little.** With the query's E slice in hand, a SKU costs one lookup per stocked location (most SKUs have one to three). The category's tens of thousands of SKUs are then a loop, or set operations: for tier t, the SKUs whose best tier is ≤ t are the union over (location, class) pairs that reach the zone within t of (stock at the location ∩ SKUs of the class). That's the shape of C.
- **A can't store a tier per zone per document.** 10 M SKUs × 6,663 zones is 67 billion values, and they change with every slot. A must materialize something coarser and accept the cost of changing it; that's its open question (#26).
- **B is the same union, done by the engine.** "Locations that reach the zone within t" (per weight class) becomes a terms filter on each document's stocked locations. Its open question is expressing the minimum over locations for `fastest` and `tier_counts` (#27).
- **Stock events** only touch "SKU → locations with stock": no layer of the table changes. **Rate changes** (W3) rebuild R for one service, and E where it depended on it.

## The Go and Rust libraries

`lib/go` and `lib/rust` have the same structure. Each builds zones and weight classes once, and builds E per query, for the query's zone only (`Slice`). Measured on an Apple M3 Pro with one thread and no HTTP, over the correctness queries:

| | Go, M | Go, L | Rust, M | Rust, L |
|---|---:|---:|---:|---:|
| Load (Parquet → memory) | 1.7 s | 17 s | 0.37 s | 4.1 s |
| Zones + weight classes | 0.3 s | 3.0 s | 0.17 s | 1.9 s |
| Peak memory (whole test run, L) | | 3.0 GB | | 1.8 GB |
| One query: p50 / p99 | 0.15 / 1.4 ms | 1.3 / 26 ms | 0.12 / 1.1 ms | 1.3 / 24 ms |

The two take about the same time per query, because the work is the same and memory latency bounds it.

At L the query time is mostly random reads of stock. The category's SKUs are scattered across a 10 M row array ordered by SKU id. Ordering stock by category is the first tuning to try in C (#24, #25).
