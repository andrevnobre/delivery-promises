# lib/go

The Go library shared by the Go candidates. It implements [docs/promise-table.md](../../docs/promise-table.md):

- `Load(dir)` reads a generated dataset (format 2): areas and holidays, locations, services, rate rows as columns, SKUs with their category order, and stock as a compact CSR.
- `BuildZones` sweeps the range boundaries into zones, the same as `promise_ref.zones` with the area included (zone and interval counts are checked against the reference).
- `NewTable` adds weight classes and a cache of the date chain. `Table.Slice(zone, now)` is the E layer for one query: the best option per location, weight class and method.
- `Table.Listing(query, stock)` answers `POST /listing` (docs/candidate-interface.md), and `AppendJSON` writes the body.
- `ParseEvents` validates a `/stock-events` batch as a whole; `Stock.Apply` applies it. `ReplaceService` builds new `Rates` for a `/rate-tables` request; a new `Table` over them is swapped in by the candidate.
- `Stock` takes stock events. A SKU touched by an event gets its own copy, so readers never see a half-written row.

Correctness: the W2 probes (each SKU changes from "before" to "after" at its event) and the W3 probes (each page changes when the tables are replaced) pass on S. Every query in `correctness.jsonl` returns the expected answer. That's 500 of 500 at S, 5,000 of 5,000 at M (seeds 42 and 7) and 2,000 of 2,000 at L.

    go test -short ./...                         # unit tests, plus S if it was generated
    go test ./...                                # also M and L, if generated
    PROMISE_SCALE=L-42 go test -run LoadCost -v  # load time, heap, one-thread latency

The library is the correct baseline, not the tuned one. Tuning belongs to the candidates (#24).
