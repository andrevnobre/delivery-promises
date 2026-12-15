# lib/rust

The Rust library shared by the Rust candidates. It's a port of [lib/go](../go), with the same structure and the same checks, and it implements [docs/promise-table.md](../../docs/promise-table.md):

- `Dataset::load(dir)` reads a generated dataset (format 2) and returns the rate rows separately (`Rates`), because they can be replaced.
- `build_zones` sweeps the range boundaries into zones. Its zone and interval counts are checked against the reference.
- `Table::new(ds, rates)` adds weight classes and a cache of the date chain. `Table::slice(zone, now)` is the E layer for one query.
- `parse_query` and `Table::listing` answer `POST /listing`; `write_json` writes the body.
- `Dataset::parse_events` validates a `/stock-events` batch as a whole, and `Stock::apply` applies it.
- `Dataset::replace_service` builds new `Rates` for a `/rate-tables` request. The candidate swaps in a new `Table` built over them.

Correctness:

- Every query in `correctness.jsonl` returns the expected answer: 500 of 500 at S, 5,000 of 5,000 at M on seeds 42 and 7, and 2,000 of 2,000 at L.
- The W2 and W3 probes pass on S.

    cargo test --release                              # unit tests, plus S if it was generated
    PROMISE_FULL=1 cargo test --release               # also M and L, if generated
    cargo run --release --example load_cost L-42      # load time and one-thread latency

This library is the correct baseline, not the tuned one. Tuning belongs to the candidates (#25).
