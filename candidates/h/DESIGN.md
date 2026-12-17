# H: drawn areas keyed by H3 cell

Candidate H of [geo-protocol.md](../../docs/geo-protocol.md), section 6. Built on C-rust as frozen in Phase 5 and on the Rust library's drawn areas (#48).

**Design review: approved by André on 2026-12-17**, both review questions as proposed (the conservative-box classification with the runtime guard and the check against X counts as exact; tuning starts at resolution 9 on seed 7).

## What has to be fast

A query with a point needs the set of drawn areas that hold it. Everything after that is the library's `Table::add_drawn` and C-rust's scan, the same as in the reference X. So H differs from X in one place only: **how a point finds its areas**, and how an area event updates that.

The data card (#45) says what that place looks like:

- at L, 2,000 areas, up to 46 of them over one place in São Paulo (median 5 where there is any);
- about 28 thousand distinct sets of areas over the map;
- at H3 resolution 9 (0.1 km² per cell), 145 thousand cells touch an area, and 17% of an area's cells are crossed by its edge.

X finds candidates through a 5.5 km grid of bounding boxes and tests each exactly. In São Paulo at L that can be dozens of tests of 12 to 64 edges per query.

## Design

**Index.** A hash map from H3 cell (resolution 9 by default, `--res`) to two short lists of area indexes: areas that hold the **whole cell**, and areas whose **edge crosses** the cell. Cells no area touches aren't stored.

**Query.** Point → its H3 cell (h3o) → the cell's entry. Areas in the first list hold the point with no test. Areas in the second get the exact test (`Polygon::contains`), counted in `X-Shape-Tests`. With 17% of an area's cells on its edge at resolution 9, most queries under an area should need few tests or none.

**Exactness.** H3 isn't part of the semantics (protocol section 2), so the index must never change an answer:

- A cell is classified against an area with a **conservative box**: the bounding box of the cell's boundary vertices, widened by 5% of its size on each side (an H3 edge bulges slightly outside the straight line between its vertices). `Polygon::classify_box` (lib) says exactly whether the box is all inside, all outside, or crossed. "All inside" goes to the first list, "crossed" to the second, "all outside" nowhere. Since the cell lies inside its box, "all inside" is safe.
- Which cells to classify for an area: every cell that covers its bounding box widened by one cell edge (h3o's tiler, "covers" mode). Any point of the area is in the area's box, so its cell is among them.
- At query time, a guard: the point must lie in its cell's conservative box. If it ever doesn't (it shouldn't), the query falls back to X's path (every area whose bounding box holds the point, tested exactly). The fallback count is logged.
- Built with a check against X: on every buyer point of the pool and a million random points around the stores, H's set of areas equals the exact scan's.

**Area events.** An event replaces one polygon: remove the area from the cells of its old shape, classify the cells of the new one, insert. About 600 cells at resolution 9, each a box test against up to 64 edges: well under a millisecond. Done under a write lock on the index; a query takes the read lock once, to read its cell's entry.

**Memory.** At L, about 145 thousand cells with a few indexes each: a few MB.

## What I expect

The index replaces a handful of exact tests per query with a hash lookup. An exact test on a 64-gon is about a hundred integer multiply-adds, so X's cost at L is probably tens of microseconds per query, against a listing that takes milliseconds. **H may not be measurably faster than X.** If so, that is the phase's answer: with exact integer geometry, drawn areas don't need a cell index at this scale, and the zone idea carries over without one.

Where H could matter, and what tuning (#51) would look at:

- resolution: 8 (fewer cells, more on the edge) against 10 (seven times the cells, 7% on the edge);
- the tail at L in São Paulo, where 46 areas stack;
- area change lag under W1 load, if rebuilding cells under the write lock holds queries back.

## Review questions for André

1. Is the conservative-box classification, plus the runtime guard and the check against X, enough to call H exact?
2. Resolution 9 to start, tuned on seed 7: agreed?

## Checked so far (seed 7, Apple M3 Pro)

`target/release/h --data <dataset> --check-index 1000000 --res <r>`: a million random points in and around the areas' boxes, the index's set of areas against the exact scan of every area whose box holds the point.

| | M-7, res 8 | M-7, res 9 | M-7, res 10 | L-7, res 8 | L-7, res 9 | L-7, res 10 |
|---|---:|---:|---:|---:|---:|---:|
| Cells in the index | 14,539 | 92,344 | 621,790 | 22,932 | 149,094 | 1,014,753 |
| Index build | 0.08 s | 0.5 s | 4 s | 0.4 s | 2 s | 18 s |
| Points where index and scan differ | 0 | 0 | 0 | 0 | 0 | 0 |
| Fallbacks (point outside its cell's box) | 0 | 0 | 0 | 0 | 0 | 0 |
| Areas holding a point (mean) | 3.0 | 3.0 | 3.0 | 13.0 | 13.0 | 13.0 |
| Exact tests per point, H | 1.83 | 0.69 | 0.27 | 7.97 | 3.03 | 1.18 |
| Exact tests per point, scan of boxes | 3.85 | 3.85 | 3.85 | 17.1 | 17.1 | 17.1 |

The points are drawn around the areas, so these are the stores' neighbourhoods, not the W1 mix (most buyers are far from any store). Correctness through the interface on M-7-geo: 5,000 of 5,000 equal to the expected answers.

Quick runs on M-7 (20 s per rung, one repetition, laptop busy generating L workloads; they don't count):

| | X | H |
|---|---:|---:|
| Golden (postal + geo); correctness sample | 51/51; 200/200 | 51/51; 200/200 |
| p99 at 100 req/s | 1.81 ms | 0.85 ms |
| Exact shape tests per query, p99 / max | 8 / 12 | 2 / 4 |
| Freshness p99; area change lag p99 | 0.10 s; 0 s | 0.10 s; 0.01 s |
| Rate change propagation | 0.68 s | 0.65 s |
| Memory | 0.21 GB | 0.23 GB |

Both pass every gate at M with a wide margin. The p99 difference is within what a 20-second quick run on a busy laptop can show; tuning and the final run will say whether it's real.
