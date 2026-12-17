# lib/rust

The Rust library shared by the Rust candidates. It's a port of [lib/go](../go), with the same structure and the same checks, and it implements [docs/promise-table.md](../../docs/promise-table.md):

- `Dataset::load(dir)` reads a generated dataset (format 2) and returns the rate rows separately (`Rates`), because they can be replaced.
- `build_zones` sweeps the range boundaries into zones. Its zone and interval counts are checked against the reference.
- `Table::new(ds, rates)` adds weight classes and a cache of the date chain. `Table::slice(zone, now)` is the E layer for one query.
- `parse_query` and `Table::listing` answer `POST /listing`; `write_json` writes the body.
- `Dataset::parse_events` validates a `/stock-events` batch as a whole, and `Stock::apply` applies it.
- `Dataset::replace_service` builds new `Rates` for a `/rate-tables` request. The candidate swaps in a new `Table` built over them.

Phase 7, drawn areas ([docs/geo-protocol.md](../../docs/geo-protocol.md), domain section 11), in `geo.rs`:

- `Dataset::load_geo(dir)` also reads the `geo_*` files: dark stores join `locations`, the drawn service joins `services`, their stock joins `stock`, and `ds.drawn` holds the areas (`initial`, by index in id order) and the drawn tables, each with its rows in the order that settles overlaps (transit, price, area id).
- `Polygon::new` validates a simple polygon; `contains(point)` is the exact test, in i128 integer arithmetic, boundary inclusive, a port of `promise_ref.drawn`. `classify_box` says exactly whether a box is all inside, all outside or crossed by an edge, for candidates that index areas by cells.
- `parse_query` reads an optional `point` (`invalid_point` otherwise). `Table::add_drawn(&mut slice, now, holds)` adds drawn options to a slice, given which areas hold the point; `Table::listing_at(q, stock, holds)` is the category listing with them. How `holds` is answered (a scan, a grid, cells) is each candidate's design.
- `Drawn::parse_area_events` validates an `/area-events` batch as a whole (`unknown_area`, `invalid_area`). The candidate keeps the current shapes.

Correctness:

- Every query in `correctness.jsonl` returns the expected answer: 500 of 500 at S, 5,000 of 5,000 at M on seeds 42 and 7, and 2,000 of 2,000 at L.
- The W2 and W3 probes pass on S.
- Phase 7: every geo correctness query, with areas tested by a plain scan, returns the expected answer: 500 of 500 at S-7, 5,000 of 5,000 at M-7 and M-42 (about 1,100 of them with a same-day option from a dark store); the area probes of S-7 pass when replayed through `parse_area_events`; `contains` agrees with an exact rational count on 15,000 random points and star polygons.

    cargo test --release                              # unit tests, plus S if it was generated
    PROMISE_FULL=1 cargo test --release               # also M and L, if generated
    cargo run --release --example load_cost L-42      # load time and one-thread latency

This library is the correct baseline, not the tuned one. Tuning belongs to the candidates (#25).
