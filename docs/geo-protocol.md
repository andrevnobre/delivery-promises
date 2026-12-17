# Geo protocol (Phase 7)

> **Status: FROZEN on 2026-12-17**, before any Phase 7 candidate was built or measured. Approved by André as drafted, with the five decisions below. This commit is the pre-registration. Any change from here on is an amendment at the end of this file, with its date and reason; results measured before an amendment are kept and reported.

Everything not stated here follows the benchmark protocol, as amended. Section numbers in brackets point to it.

## 1. Question

Same-day and quick-commerce delivery isn't priced by postal ranges. A store draws its area on a map, a radius or a polygon, and changes it during the day when it's busy. When some services are drawn this way, **can a category listing still be filtered and sorted by delivery promise within the gates of Phase 5, with exact answers, and with an area change visible in seconds?**

The zone idea of [zones.md](zones.md) still holds: a set of places where no table changes its answer. Only the key changes, from a postal interval to a place on the map. The question is whether a cell index (H3) keeps that cheap, and what it buys over testing the shapes on every query.

## 2. Geometry

- **Coordinates are integers**: latitude and longitude in millionths of a degree (about 0.1 m). Every test below is then exact integer arithmetic, the same in every language.
- **An area is a simple polygon**: one ring of at least 3 vertices, no holes, edges that don't cross. Edges are straight lines in (longitude, latitude). Brazil doesn't cross the antimeridian, so nothing wraps.
- **Inside includes the boundary.** A point on an edge or a vertex is inside.
- **A radius is a polygon.** The generator turns "r km around a point" into a regular 64-gon, so the spec, the oracle and every candidate only know polygons. Nobody computes a great-circle distance, and nobody disagrees on the last bit of one.

H3 is not part of the semantics. It is one candidate's index (section 6), and its answers must equal the exact test.

## 3. Semantics

Additions to the domain spec (#46), everything else unchanged:

- A **listing query** carries a **point** beside the postal code. The postal code still gives the destination area, so its holidays, time zone and tiers. The point is trusted as given: matching an address to a point is out of scope. A malformed point is an error (`invalid_point`).
- A service is either **postal** (as today) or **drawn**. A drawn service's rate table for an origin has rows of (area, weight band, price, transit days) instead of postal ranges. It has no restricted ranges: a store that doesn't deliver somewhere doesn't draw it.
- Option condition 4 of [spec section 6] becomes, for a drawn service: **a row's area contains the point** and the row covers the billable weight.
- **Rows of a drawn table may overlap** (rings around a store: the inner one cheaper). Among the rows that contain the point and cover the weight, the one with the fewest transit days applies, then the lowest price, then the lowest area id.
- Everything after the option is found (dates, tiers, best option, listing) is spec sections 6 to 8 as written.

## 4. Data

New in the generator (#45), on the existing datasets. All synthetic.

- **Dark stores**: new locations of kind `store` with a point, placed by population in the municipalities of 500k+ people: **200 at M, 1,000 at L**. Each stocks a small assortment drawn by popularity: 3,000 SKUs at M, 10,000 at L.
- **One drawn service**, `quick`, method `same_day`, transit 0, Monday to Sunday, from dark stores only. Each store draws two rings: an inner one (radius 1.5–3 km) and an outer one (3–8 km, higher price). For 30% of stores the outer ring is a hand-drawn-like polygon of 12–40 vertices instead of a circle.
- **Buyer points**: every query has one. Municipality by population, as today, then a point drawn around its coordinates within a radius that grows with its population. The postal code is drawn in the same municipality, so point and code agree.
- **Area events**: a store replaces its outer ring by a smaller one when busy and restores it later, about once per store per simulated hour. They join the stock event stream.
- Seed 7 for tuning, seed 42 measured once [3]. M and L are measured.

The data card reports, per scale: areas, vertices, how many places on the map have a distinct set of areas over them, and H3 cell counts per resolution with their share of boundary cells.

## 5. Workloads

As in [4], with a point on every query:

- **W1**: category listings, the same filter, sort and page mix. The 10% of queries with a `methods` filter now meet drawn same-day options where stores are.
- **W2**: stock events and area events, time-compressed ×10 as before. Probes on area events check when a SKU leaves or enters a `max_tier = 0` listing at a point the change moved in or out.
- **W3**: rate change as before, on a postal carrier.
- **W4**: cold build, drawn areas included.

## 6. Candidates

| | Design | Gated |
|---|---|---|
| **H** (H3 cells) | C-rust (as frozen in Phase 5) with zones keyed by H3 cell beside postal zones. A cell fully inside or fully outside every area near it is answered by lookup; a cell an edge crosses is answered by the exact test on those areas only. Resolution, how cells and postal zones combine, and how an area event rebuilds only the cells it touches are H's design (#49), reviewed by André before tuning. | yes |
| **X** (exact) | C-rust plus a plain grid of bounding boxes: each query tests its point against the areas whose box holds it, then runs the listing. No H3, not tuned. It puts a number on what the cell index buys. | yes, reported beside H |

Both build on the Rust library's exact point test (#48).

## 7. Metrics

Everything in [6], plus:

| Metric | Workload | Reported as |
|---|---|---|
| Area change lag | W2 | p50, p99, max: from sending the event to the first probe that sees it |
| Exact shape tests per query | W1 | p50, p99 |
| Distinct zones in use (postal × drawn) | W4 | count |

## 8. Gates

Those of [7], plus one:

| Gate | M | L |
|---|---|---|
| p99 at 100 req/s | ≤ 50 ms | ≤ 100 ms |
| Freshness lag p99 (stock) | ≤ 5 s | ≤ 10 s |
| **Area change lag p99** | **≤ 5 s** | **≤ 10 s** |
| Rate change propagation | ≤ 2 min | ≤ 10 min |
| Steady-state memory | ≤ 8 GB | ≤ 16 GB |
| Correctness | 100% | 100% |

An area change gets the stock gate, not the rate gate, because a store shrinks its area to stop orders it can't serve now: minutes late is the same as not at all.

Correctness [5]: golden cases with points (on edges, on vertices, a hair inside and outside, in cells an edge crosses, in overlapping rings, before and after an area event), 5,000 queries at M against the oracle, 2,000 at L against the batch oracle (amendment 2).

## 9. Outcome

H and X each pass or fail at M and at L, with their highest passing rate. The reference for "no drawn areas" is C-rust's Phase 5 result.

## 10. Environment and fairness

As in [9] and [10]: the final run on seed 42 on an AWS m7g.4xlarge (amendment 4), one tuning session of H on seed 7 logged in `docs/tuning-log.md`, a design review of H by André before tuning.

## 11. Out of scope

- Turning an address into a point (geocoding).
- Travel time: areas are shapes, not isochrones from a road network.
- Delivery slots within a day: quick commerce still shows as tier 0.
- Polygons with holes, or more than one ring per area.
- Search listings (Phase 6): queries here are category listings.

## Decisions at freeze

Approved by André on 2026-12-17:

1. Coordinates as integer millionths of a degree, and radii as 64-gons, so the answer is exact everywhere (section 2).
2. Overlapping rows in a drawn table, settled by fewest transit days, then price, then area id (section 3).
3. Data sizes: 200 / 1,000 dark stores, two rings each, 30% hand-drawn outer rings (section 4).
4. A new gate: area change lag p99 ≤ 5 s at M, ≤ 10 s at L (section 8).
5. X gated like H, not only a reference (section 6).

## Amendments

None yet.
