# Candidate interface

Every candidate (A, B, C-rust, C-go, and the no-op) is a process that speaks this HTTP/JSON interface. The harness (workload, load generator, correctness checker, measurements) only ever talks to it, so it never knows which architecture is behind it. Section numbers refer to [domain.md](domain.md) and [benchmark-protocol.md](benchmark-protocol.md).

HTTP/JSON was picked because it is simple to serve from Rust, Go and from a small service in front of OpenSearch, and its cost is the same for every candidate. The no-op candidate measures that cost (protocol, section 9).

## Process

Each candidate lives in `candidates/<name>/` with a `candidate.json`:

```jsonc
{
  "name": "noop",
  "build": ["go", "build", "-o", "bin/noop", "."],          // run once, in the candidate's directory
  "start": ["bin/noop", "--data", "{data}", "--listen", "{listen}"],
  "containers": [],                                          // Docker containers whose memory counts (e.g. OpenSearch)
  "versions": {"go": ["go", "version"]}                      // optional: recorded with the results
}
```

- The harness runs `build`, then `start` with `{data}` replaced by the absolute path of a generated dataset directory ([dataset-format.md](dataset-format.md), format 2) and `{listen}` by `127.0.0.1:<port>`. In Phase 6, `{search}` is the URL of the shop's search stand-in (see Search listings).
- `{work}` (optional in `start`) is replaced by an empty directory, wiped before every start. Anything the candidate keeps on disk (index files, an engine's data directory, bind-mounted into Docker if needed) goes there: its size is the "index size on disk" of W4. The dataset directory is read-only.
- The candidate reads the dataset from there, by itself, in whatever way it likes. Building its index is part of the cold build (W4), which ends at the first correct answer.
- The harness polls `GET /ready` until it answers 200. It stops the candidate with SIGTERM, then SIGKILL after 10 s.
- Memory (protocol, section 6) is the RSS of the started process and its children, plus the memory of every container in `containers`. Containers are started by the candidate's `start`, or by a script it runs, and must be gone after it exits.

## Transport

HTTP/1.1 on loopback, keep-alive, no TLS, no compression. Request and response bodies are UTF-8 JSON (`Content-Type: application/json`). The load generator keeps many connections open and sends requests concurrently on them; a candidate must answer concurrent requests correctly.

## `POST /listing`

A listing page for one category (domain section 8, protocol section 3).

```jsonc
{
  "category": "c-00000012",
  "postal_code": "01310100",                 // raw, as a user would type it
  "now": "2027-03-08T10:15:00-03:00",        // ISO 8601 with offset
  "max_tier": 1,                             // optional; omitted or null = no filter
  "methods": ["express", "same_day"],        // optional; omitted or null = no filter
  "sort": "relevance",                       // "relevance" or "fastest"
  "offset": 0,
  "limit": 48
}
```

The candidate list of section 8 is **every SKU of the category, in relevance order**: `skus.parquet`'s `relevance` descending (it's unique, so there are no ties). In the reference: `promise_ref.parquet.load_categories`.

Response, 200:

```jsonc
{
  "total": 1530,
  "tier_counts": [0, 812, 402, 210, 61, 20, 9, 4, 2, 1, 9],   // tiers 0..10, always 11 numbers
  "page": [
    {"sku": "sku-00012345", "best_tier": 1,
     "methods": {"standard": {"tier": 2, "price": 1590}, "express": {"tier": 1, "price": 2890}}},
    {"sku": "sku-00067890", "best_tier": null, "methods": {}}
  ]
}
```

Exactly the oracle's `ListingResult` (`promise_ref.oracle.listing`) and the `expect` of the golden listing cases: per method only `tier` and `price`, only the methods in `methods` when it is set; a method with no option is absent; `best_tier` is `null` when the SKU is undeliverable. Key order and whitespace don't matter; the checker compares parsed JSON.

**`now`.** A candidate must answer for the `now` it is given (domain section 7). In the workloads `now` stays within one simulated day from Monday 08:00 in São Paulo and grows with the send schedule, but concurrent requests can arrive slightly out of order, and the correctness checker sends `now` values on their own. A candidate may cache per time slot; it may not assume arrival order.

**Stock** is the current state: the initial `stock.parquet` with every accepted stock event applied. `now` doesn't select a past stock state.

## Search listings (Phase 6)

In Phase 6 ([search-protocol.md](search-protocol.md)) a listing names a **search query token** instead of a category:

```jsonc
{"search": "q-00000123", "postal_code": "01310100", "now": "2027-03-08T10:15:00-03:00", "max_tier": 1, "sort": "fastest", "offset": 0, "limit": 48}
```

- Exactly one of `category` and `search`; both or neither is `bad_request`. Everything else, the response included, is as above.
- The candidate list is **every SKU the token matches, in relevance order**: the rows of `search_terms.parquet` with that query, by `skus.parquet`'s `relevance` descending ([dataset-format.md](dataset-format.md)). In the reference: `promise_ref.parquet.load_search`.
- A token not in `search_queries.parquet`: **400** `unknown_query`.
- **The shop's search.** The harness builds an OpenSearch stand-in once per dataset (`promise_harness search build M-7`, then `search up M-7`) and passes its URL as `{search}` in `start`. Index `items`, one document per SKU: `sku` (integer, the row in `skus.parquet`), `rank` (integer, 0 = most relevant, so relevance order is `rank` ascending) and `q` (keyword, the tokens it matches). A candidate may add its own indexes to that OpenSearch but must not change `items` or its settings. Whether a candidate reads `search_terms.parquet` itself or asks the search is up to its design; the gated candidate P asks the search (protocol, section 5).
- **What the search cost, per response.** A candidate that calls the search sets three response headers on every `/listing` answer: `X-Search-Calls` (HTTP calls to the search for this query; `0` when the shortcut answered), `X-Search-Bytes` (request plus response bodies sent to and read from the search) and `X-Search-Micros` (wall time spent waiting on the search). The load generator summarizes them per run (p50, p99, shortcut share) for protocol section 7. The numbers are the candidate's own report; the runner also records OpenSearch's own search counter (`query_total`, every index) before and after W1, next to them.
- `check --golden --search` runs the golden cases as search listings: the golden dataset has `q-00000000` with the SKUs of `c-00000000` and `q-00000001` with those of `c-00000001`.

## Drawn areas (Phase 7)

In Phase 7 ([geo-protocol.md](geo-protocol.md), domain section 11) a listing may carry the buyer's **point**, in integer millionths of a degree:

```jsonc
{"category": "c-00000012", "postal_code": "01310100", "point": {"lat": -23561684, "lng": -46655981}, "now": "2027-03-08T10:15:00-03:00", "sort": "relevance", "offset": 0, "limit": 48}
```

- Optional: without it, drawn services offer nothing. Anything but an object with exactly two integer fields `lat` (±90,000,000) and `lng` (±180,000,000) is **400** `invalid_point`.
- The dataset's `geo_*` files ([dataset-format.md](dataset-format.md)) hold the dark stores (also valid `location`s for stock events), the drawn service, the areas, the drawn rate rows and the dark stores' stock. A Phase 7 candidate reads them beside the postal files; earlier candidates ignore them, and give the same answers as before to queries without a point.
- **Exact shape tests, per response.** A Phase 7 candidate sets `X-Shape-Tests`: how many point-in-polygon tests on an area's shape this query made (protocol section 7). The load generator summarizes it per run (`shape_tests`: p50, p99), like the search headers.
- `check --golden --geo` runs `golden/geo/` through the interface on `data/generated/golden-geo`, area events included.

### `POST /area-events`

A batch of area events, applied in order, after every batch accepted before it: each replaces one area's polygon.

```jsonc
{"events": [
  {"ts": "2027-03-08T13:05:00.000Z", "area": "ga-000123", "lat": [-23561684, ...], "lng": [-46655981, ...]}
]}
```

- `ts` is informational, as for stock events. **202** once accepted; the area change lag (W2) is measured by probe queries from the moment the request was sent.
- An unknown area: **400** `unknown_area`. A polygon that isn't simple (domain section 11), or coordinates that aren't integers in range: **400** `invalid_area`. Either way nothing from the batch is applied.

## `POST /stock-events`

A batch of stock events, applied in the order given, after every batch accepted before it.

```jsonc
{"events": [
  {"ts": "2027-03-08T13:00:00.125Z", "sku": "sku-00012345", "location": "dc-00000003", "available": 0}
]}
```

- `available` is the new absolute value (as in `stock_events.parquet`). A (SKU, location) pair with no stock row is allowed and creates one.
- `ts` is informational: the replay compresses time, so it isn't the wall clock. State changes when the event is accepted, not at `ts`.
- Response **202** once accepted. It doesn't have to be visible yet: the freshness lag (W2) is measured by probe queries, from the moment the request was sent.
- An unknown SKU or location: **400** and nothing from the batch is applied.

## `POST /rate-tables`

Replaces **every** rate table of one service, from every origin (W3).

```jsonc
{"service": "economy", "path": "/abs/path/to/economy-v2.parquet"}
```

The tables are a Parquet file with the `rate_rows.parquet` schema, holding only rows of that service: a JSON body would be close to a gigabyte for the largest service at L. After the change, the service has a table from an origin exactly when the file has rows for that origin. Service attributes (method, working days, cubic divisor, restricted ranges) don't change.

Response **202** once the request is accepted; the candidate reads the file and swaps when it's ready. Queries keep being answered meanwhile, from the old tables or the new, never a mix within one query. W3 measures the time until every query reflects the new tables.

An unknown service, a missing file or invalid rows: **400**, nothing changes.

## `GET /ready`

**200** `{"ready": true}` when the dataset is loaded and every update accepted so far is visible to queries; **503** `{"ready": false}` before that. Used at startup (W4) and between runs to make sure a candidate isn't still catching up from the previous one. Not used to measure freshness.

## Errors

Any 4xx has a body `{"error": "<code>"}`:

| Code | When |
|---|---|
| `unknown_category` | `category` isn't in `categories.parquet` |
| `unknown_query` | `search` isn't in `search_queries.parquet` (Phase 6) |
| `invalid_postal_code` | the country adapter can't parse it (domain section 2) |
| `unknown_postal_code` | parsed, but no leaf area covers it |
| `unknown_sku`, `unknown_location`, `unknown_service` | updates naming something that doesn't exist |
| `invalid_point` | `point` isn't two integers in range (Phase 7) |
| `unknown_area`, `invalid_area` | an area event naming an area that doesn't exist, or a polygon that isn't simple (Phase 7) |
| `bad_request` | anything else: malformed JSON, missing field, `sort` not one of the two, negative `offset`, `limit` outside 1..1000, `max_tier` outside 0..10, unknown method |

The correctness checker compares error codes too: a query the oracle rejects must be rejected with the same code. `duplicate_sku` and `unknown_sku` from the golden listing cases can't happen in a category listing; the golden cases still run against the reference, not through this interface.

## The no-op candidate

`candidates/noop` (Go, standard library only) answers `/listing` with one fixed 48-item page, accepts every update and is always ready. It reads no dataset and does no work beyond reading the request body and writing the response. Running the load generator against it measures the harness's own overhead and ceiling on the test machine; that's reported next to every result (protocol, section 9).
