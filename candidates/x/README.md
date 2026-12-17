# X: exact shape tests per query (reference, Phase 7)

The reference of [geo-protocol.md](../../docs/geo-protocol.md), section 6: **C-rust as frozen in Phase 5, plus drawn areas tested exactly on every query.** No H3, not tuned. It puts a number on what a cell index (candidate H, #49) buys.

- **Loading.** `Dataset::load_geo`: the dark stores join the locations (and get a stock bitmap each, like any location), the drawn service joins the services, and their stock joins the stock.
- **Finding the areas at a point.** A grid of 0.05° cells (about 5.5 km). An area is listed in every cell its bounding box touches. A query looks up its point's cell, skips areas whose box doesn't hold the point, and runs the exact test (`Polygon::contains`, integer arithmetic) on the rest. Each test is counted and sent back in `X-Shape-Tests`.
- **The listing.** C-rust's slice for the postal zone, then `Table::add_drawn` with the areas that hold the point, then C-rust's scan unchanged. A dark store's options now sit in the per-(location, class) tier table like any other location's.
- **Area events.** `Drawn::parse_area_events` validates a batch as a whole; the engine replaces each polygon and moves the area between grid cells under a write lock. A query reads the shapes under a read lock, once, before it builds its slice.

Everything else (stock events, rate tables, the HTTP layer) is C-rust's, line for line.

## Checked on seed 7

| | S-7 | M-7 |
|---|---:|---:|
| Golden (postal + geo) | 51/51 | 51/51 |
| Correctness queries equal to the expected answers | 200/200 (quick run) | 5,000/5,000 |
| Quick run: p99 at 100 req/s; shape tests p99 | 1.64 ms; 1 | 1.81 ms; 8 |
| Quick run: freshness p99; area change lag p99 | 0.10 s; 0.10 s | 0.10 s; 0 s |
