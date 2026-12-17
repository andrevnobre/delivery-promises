# Workloads and load generation

How the workloads of [benchmark-protocol.md](benchmark-protocol.md) section 4 become files, and how they are played against a candidate ([candidate-interface.md](candidate-interface.md)). Every candidate gets the same files.

    uv run python -m promise_harness workload M --seed 7     # data/generated/M-7 → data/workloads/M-7

Generated once per (scale, seed), never committed. Same seed, same bytes. `manifest.json` records the parameters, counts, the dataset's file hashes and a SHA-256 of every workload file.

## The clock

Every W1 file is a **run** of 360 s: 60 s of warm-up, then 5 minutes measured. Over a run, `now` covers one simulated day, from Monday 2027-03-08 08:00 in São Paulo to Tuesday 08:00 (240× faster than real time):

    now = 08:00 + send time × 24 h / 360 s

So within a run, candidates cross every location's cutoff and midnight in every time zone, as the protocol asks. `now` is written with the São Paulo offset (`-03:00`) and second precision. The stock events of W2 start at Monday 10:00, inside the same day.

## W1: listing queries

One file per offered rate: `w1-0025.tsv`, `w1-0050.tsv` ... `w1-0800.tsv`. Each line is a request:

    <send time in µs from the start of the run> TAB <JSON body of POST /listing>

Send times are a Poisson process at the offered rate (exponential gaps), so arrivals bunch up the way real traffic does. Each rate has its own draw; the same file is used for all three repetitions.

| Field | Drawn |
|---|---|
| `category` | by `traffic_weight` (1 / size rank) |
| `postal_code` | municipality by population (IBGE 2022), then a key uniform over that municipality's ranges |
| filters | 65% none · 20% `max_tier` ∈ {0, 1, 2} · 10% `methods` = `["express", "same_day"]` · 5% both (amendment 1) |
| `sort` | 85% `relevance` · 15% `fastest` |
| page | 48 items; page 1: 80% · pages 2–5: 15% · pages 6–20: 5%, uniform within each group. A page past the end is a valid query with an empty page |

`methods` = `["express", "same_day"]` is the "fast delivery" filter: SKUs with at least one of the two.

## Correctness sample

`correctness.jsonl`: one `{"id": …, "query": {…}}` per line, drawn like W1 with `now` uniform over the day. 500 at S, 5,000 at M, 2,000 at L (protocol section 5). The checker (#18) computes the expected answers.

## W2: freshness

**`w2-events.tsv`**: all of `stock_events.parquet` (one hour) compressed ×10 into one 360 s run, in batches every 100 ms. Each line is a `POST /stock-events` body, sent when its 100 ms window closes. At L that's about 280 events per batch, 2,800 events per second. W2 runs together with the W1 file at 100 req/s, from a freshly started candidate.

**`w2-probes.jsonl`**: events whose effect is visible, with a query that shows it (200 at M and L, 50 at S). An event is a probe when:

1. it flips availability at a location (to or from 0): otherwise nothing a query shows can change;
2. no other event touches the same SKU within ±30 s of it, so what a probe sees is this event's doing;
3. at a destination drawn by population and at the `now` of its send time, the SKU's best tier differs before and after the event (oracle, on the SKU's own stock replayed up to the event).

The probe query is the SKU's category, **no filters, relevance order**, at the page that holds the SKU. Without filters a SKU's position is its relevance rank in its category, whatever the stock, so the probe always knows which page to read; and a best tier that changes is exactly a SKU entering or leaving a `max_tier` filter. Each probe line has the query, the event, and the expected page item `before` and `after`. **Freshness lag** = time from sending the event's batch to the first probe answer equal to `after` (#19). An answer that is neither `before` nor `after` is a correctness failure (protocol section 5.4).

## W3: rate change

**`w3-post.parquet`**: new tables for the **post** carrier, the largest (73% of rate rows at L), with the `rate_rows.parquet` schema. Every row changes: price × U(1.05, 1.30), rounded to 10 cents (+10 if rounding gave the old price); transit days +1 or −1 at random (+1 when it's 1 or less). Sent as `POST /rate-tables {"service": "post", "path": …}` 120 s into a W1 run at 100 req/s, from a freshly started candidate with no stock events.

**`w3-probes.jsonl`**: 100 queries (50 at S) at the `now` of the submit time, page 1 of a category by traffic, no filters, whose page differs between old and new tables. Each line has the query and the expected page `before` and `after`. Propagation = time from submit until every probe answers `after`. Probes compare the page only; `total` and `tier_counts` are covered by the correctness check.

## Computing expectations at L

The oracle can't load L. `promise_ref.local.LocalOracle` keeps the big files as Arrow columns and, per question, builds a small dataset holding only the rate rows that cover the destination key and the stock of the SKUs asked about. Nothing outside that slice can change those promises, so the answer is the oracle's; on M it matches the full oracle on 2,000 of 2,000 sampled promises.

## Search workloads (Phase 6)

`promise_harness workload M --seed 7 --search` writes the same files to `data/workloads/M-7-search/` ([search-protocol.md](search-protocol.md), section 6), and `expected M --seed 7 --search` their answers:

- W1 and the correctness sample: a **search query token drawn by traffic** (`search_queries.parquet`) instead of a category; postal codes, filters, sort and pages drawn exactly as before.
- W2: the same event batches. A probe's query is a token that holds the probed SKU, drawn by traffic among those that do; a SKU no query matches (1–3% of the catalog) can't be probed and is skipped. The page is the one the SKU is on, in relevance order.
- W3: the same new post tables; probes on the first page of tokens drawn by traffic.
- The manifest has `"listing": "search"`.

Category workloads are unchanged by this: regenerated S-7 files have the same SHA-256 as before.

| | M-7 | M-42 | L-7 | L-42 |
|---|---:|---:|---:|---:|
| W2 events tried to find 200 probes | 1,846 | 1,867 | 4,426 | 4,201 |
| W3 first pages tried to find 100 probes | 100 | 100 | 106 | 100 |
| Workload generation | 2.6 min | 2.4 min | 22 min | 21 min |
| Expected answers | 8.6 min (5,000) | 9.3 min (5,000) | 37 min (2,000) | 42 min (2,000) |
| Peak memory (generation, answers) | | | 5.2 GB, 5.9 GB | 5.9 GB, 6.0 GB |

The expected answers take about twice as long as for categories: a query lists 8–9 thousand SKUs on average at M (weighted by traffic) against 3.7 thousand for a category, and about 71 thousand at L. L needed more W2 events per probe found (about 21 against 9 at M); the reason wasn't investigated, since the protocol only asks for 200.

The runner's `--search` mode (`run <candidate> M --search`) uses these, starts the search stand-in and passes its URL as `{search}`; see [running.md](running.md). A candidate reports what the search cost per query in response headers (`X-Search-Calls`, `X-Search-Bytes`, `X-Search-Micros`, [candidate-interface.md](candidate-interface.md)); the load generator adds a `search` block to its result: p50/p99 of each, and the share of queries with 0 calls (the shortcut).

## Geo workloads (Phase 7)

`promise_harness workload M --seed 7 --geo` writes `data/workloads/M-7-geo/` ([geo-protocol.md](geo-protocol.md), section 5), and `expected M --seed 7 --geo` their answers. They need the dataset's `geo_*` files (`promise_gen geo M --seed 7`).

- **Every query carries a buyer point.** Postal code and point are drawn together, uniformly from the dataset's pool (`geo_points.parquet`, itself drawn by population, so code and point are in one municipality). Categories, filters, sort and pages as before.
- **W2** replays the stock events and the dark stores' stock events, merged by time, as one stream of batches to `POST /stock-events`, and the area events as `w2-area-events.tsv` (same ×10 compression and 100 ms batches) to `POST /area-events`. The stock probes are drawn as before, with a point. **Area probes** (20 at S, 100 at M and L) go in the same `w2-probes.jsonl` with `"kind": "area"`: for an area event, a point it moves in or out of the area (drawn in the union of the old and new shapes' boxes until one is), a postal code in the store's municipality, and a SKU stocked at the store whose best tier enters or leaves 0 there. Quiet as stock probes: no stock event for the SKU and no other area event on an area whose box holds the point within ±30 s. The runner reports their lag apart, as the area change lag (protocol section 7).
- **W3**: the same new post tables, probes with points. W3 sends no stock or area events, so its probes use the initial stock and shapes.
- **Probe order.** `w2-probes.jsonl` lists stock and area probes together in send order: the runner starts probes in file order on a pool of 64, and a probe listed late would start after its event and see a later state.
- The manifest has `"geo": true`.

`run <candidate> M --geo` uses them, runs the golden cases of `golden/` and of `golden/geo/` (the latter on `data/generated/golden-geo`, written by `golden-dataset`), and gates the area change lag at the freshness gate's values.

## Load generator

`harness/loadgen` (Go): replays a schedule file open-loop.

    cd harness/loadgen && go build -o bin/loadgen .
    bin/loadgen run    --target http://127.0.0.1:8080 --schedule data/workloads/M-7/w1-0100.tsv --out r.json
    bin/loadgen ladder --target http://127.0.0.1:8080 --workloads data/workloads/M-7 --gate 50ms --out results/x

- A dispatcher hands each request to a pool of workers (256 keep-alive connections) at its scheduled time, whatever happened to the ones before. **Latency is measured from the scheduled time**, so queueing in the candidate shows up instead of slowing the sender down (no coordinated omission). Time on the wire alone is reported as `service_time_us`, for diagnosis only.
- Latencies go into HDR histograms (1 µs to 120 s, 3 significant digits): p50, p90, p99, p99.9, max; the encoded histogram is kept so runs can be merged later. Errors (transport failures, non-2xx) count as requests with their latency, and any error fails the rate.
- **Threads**: Go code runs on 2 OS threads (`GOMAXPROCS=2`). macOS has no API to pin threads to cores, so "pinned" here means limited to two; the operating system still picks the cores.
- **Ladder**: rates from the workload manifest, 3 repetitions each, median p99 per rate; a rate passes if its median p99 is within the gate and there were no errors. Stops after the first rate whose median p99 is above twice the gate. Throughput = the highest rate that passed.
- `dispatch_late_us` is how late the dispatcher itself handed requests out: the load generator's own lateness, reported with every run.
- `--speed` compresses a schedule in time, for calibrating the load generator beyond 800 req/s against the no-op candidate; never used in measurements.

### Calibration against the no-op candidate (preliminary)

On the test machine, 2 load generator threads, M-42 W1 schedule, 50 s measured. Taken while another single-threaded job was running, so it's indicative; the runner (#20) repeats it under the protocol's conditions before every measurement.

| Offered (req/s) | p50 | p99 | p99.9 | max | Dispatcher late, p99 |
|---:|---:|---:|---:|---:|---:|
| 800 | 0.37 ms | 0.69 ms | 1.0 ms | 7.6 ms | 10 µs |
| 3,200 | 0.33 ms | 1.4 ms | 2.7 ms | 16 ms | 15 µs |
| 8,000 | 0.12 ms | 0.55 ms | 1.1 ms | 2.9 ms | 18 µs |
| 16,000 | 0.16 ms | 0.79 ms | 6.1 ms | 13 ms | 43 µs |
| 32,000 | 685 ms | 1,467 ms | 1,491 ms | 1,495 ms | 969 µs |

At the highest rate of the ladder (800 req/s), the harness adds under 1 ms at p99, about 1% of the M budget. It keeps up to about 16,000 req/s and saturates by 32,000, twenty times above the ladder. So any latency a candidate shows at the ladder's rates is the candidate's.

## Generation time

| | S | M | L |
|---|---:|---:|---:|
| Time | 9 s | 2.6 min | 21 min |
| Peak memory | 0.3 GB | 0.9 GB | 3.7 GB |
| W2 events tried to find the probes | 83 | 1,930 | 4,289 |

Most of the time at M and L goes into W2 probes: only 5–10% of the events that flip availability change a SKU's best tier somewhere (the SKU is usually stocked elsewhere too), and each try filters all rate rows for one key.

### Options used by the runner

- `--log file.csv`: one line per request, warm-up included (`scheduled_unix_us,latency_us,ok`), so the runner can read latency inside any window (W1 p99 while new rate tables propagate).
- SIGINT: stop sending, wait for the requests in flight, write the result and the log. The runner uses it to end background W1 when W2 or W3 is done.
