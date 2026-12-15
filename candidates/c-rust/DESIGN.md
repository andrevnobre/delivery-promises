# C-rust: a bitmap sidecar in Rust

The same design as [C-go](../c-go/DESIGN.md), from the same spec (docs/promise-table.md), on `lib/rust`. The benchmark compares the languages, so this page lists only the differences from C-go and the reason for each.

The design is reviewed in #28, before tuning (#29).

## Differences from C-go

| | C-go | C-rust | Why |
|---|---|---|---|
| HTTP | `net/http` (standard library) | `axum` on `tokio` (multi-threaded) | Rust has no HTTP server in its standard library. axum/hyper is the common choice, as `net/http` is in Go. |
| Bitmaps | `RoaringBitmap/roaring/v2` | `roaring` crate | The standard implementation in each language. The range scan uses `range(lo..hi)` in Rust and `AdvanceIfNeeded` in Go. |
| Query work | on the request's goroutine | on the tokio worker that took the request | A query takes 0.1 to 3 ms. Moving it to a blocking pool would cost a hand-off on every request. Reading a rate table file is the only long step, and it goes to `spawn_blocking`. |
| Rate table swap | a mutex held from validation to swap; the build runs in a goroutine | validated under a mutex, then queued to one builder thread that builds and swaps in order | A Rust `MutexGuard` can't move to another thread. A queue keeps the same ordering: each change is validated against the latest accepted tables, and the views are built in that order. |
| Swapping the view | `atomic.Pointer` | `RwLock<Arc<View>>`: the read lock is held only to clone the `Arc` | The same effect, without another crate. |
| Scratch buffers | `sync.Pool` | `thread_local!` | Idiomatic in each language. tokio workers are long-lived threads. |
| `Table` holds | `*Rates` | `Arc<Rates>` | A swap shares the rate rows between the queue and the new table instead of copying 15 M rows at L. |

Everything else is the same: positions ordered by (category, relevance); a roaring bitmap of stocked positions per location; per query, a (location, weight class) → best tier table, scattered over the category's range with a min; one pass to count, filter and page; items for the page from the per-SKU quantities; stock events under one write lock shared with the scan.

## Measured so far (Apple M3 Pro)

| | S | M | L |
|---|---:|---:|---:|
| Correctness queries equal to the expected answers | 500/500 | 5,000/5,000 | 2,000/2,000 |
| One query, one thread, no HTTP: p50 / p99 | 0.02 / 0.08 ms | 0.15 / 0.32 ms | 1.0 / 3.0 ms |
| Quick run, p99 at 100 req/s over HTTP | 3.0 ms | – | – |
| Quick run: freshness p99 / propagation | 0.1 s / 0.56 s | – | – |
| Cold start to the first correct answer | 0.11 s | – | – |

The S quick run and the one-thread numbers were taken while a full C-go run was using the same machine. They'll be measured again on a quiet machine.
