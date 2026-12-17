# w

Reference W (Phase 6, [search-protocol.md](../../docs/search-protocol.md) section 5): the search hands its matches to the promise in windows of 1,000. W asks the shop's search (the OpenSearch stand-in) for a query's matches in relevance order, 1,000 at a time (`search_after` on `rank`), until it has read every match, then applies the promise to them exactly as C-rust does to a category (`lib/rust`, `Table::listing_of`). So `total`, `tier_counts` and `fastest` are exact, and a query costs one round per 1,000 matches. Not gated: it is measured at M to put a number on the loop.

    cargo build --release
    target/release/w --data ../../data/generated/M-7 --listen 127.0.0.1:8080 --search http://127.0.0.1:19300

Through the harness (starts the search stand-in itself):

    cd ../../harness && uv run python -m promise_harness run w M --quick --search

Stock events go into the library's stock directly; a rate table change rebuilds the table on a background thread and swaps it in, as in C-rust. It reports what the search cost in `X-Search-Calls`, `X-Search-Bytes` and `X-Search-Micros`.

## Checked on seed 7 (laptop)

Golden cases as search listings 32/32; M-7 5,000/5,000 (806 s one at a time, 161 ms per query; P took 19 ms). Quick run on M-7: at 25 req/s p50 41 ms and p99 2.1 s, up to 92 search calls per query (p50 2, p90 27). It can't keep up with W2's events: the event sender falls behind, so the probes' guard (no other event on the SKU within 30 s of schedule) no longer holds in real time, and 4 probes saw a later event's state. Not tuned: W is the loop as the protocol describes it.
