# Running the benchmark

One command takes a candidate through the protocol for one dataset:

    cd harness
    uv run python -m promise_harness run <candidate> M                     # seed 7: tuning (the default)
    uv run python -m promise_harness run <candidate> M --seed 42 --final   # the one measurement, Phase 5
    uv run python -m promise_harness report          # results/SUMMARY.md over every candidate

Seed 42 is measured once per candidate and scale, with the configuration frozen (protocol section 3). The runner refuses a seed 42 run without `--final`, and a quick run on seed 42. Every run during tuning uses seed 7.

Before the first run of a dataset, generate what it needs (each once, for seed 7 and seed 42):

    cd generator && uv run python -m promise_gen generate M --seed 42
    cd harness   && uv run python -m promise_harness workload M --seed 42
                    uv run python -m promise_harness expected M --seed 42
                    uv run python -m promise_harness golden-dataset

Phase 6 (search, [search-protocol.md](search-protocol.md)) also needs the search queries in the dataset and the shop's search stand-in, built once per dataset:

    cd generator && uv run python -m promise_gen queries M --seed 42      # only for datasets generated before #37
    cd harness   && uv run python -m promise_harness search build M-42    # index, verify, stop (data/search/M-42)
                    uv run python -m promise_harness search up M-42       # http://127.0.0.1:19300
                    uv run python -m promise_harness search down
                    uv run python -m promise_harness workload M --seed 42 --search
                    uv run python -m promise_harness expected M --seed 42 --search

A search run is `run <candidate> M --search`: workloads from `M-7-search`, golden cases as search listings, the stand-in started by the runner (for the golden dataset, then the dataset), warmed with every query token once, and stopped at the end. Results go to `results/<candidate>/M-7-search/`. The summary adds `search_standin` (memory alone and after W1, OpenSearch's query counter, the candidate's own indexes) and `search_memory_added_gb`, which counts toward the memory gate (protocol section 8). If the candidate changes the `items` index, the run is invalid.

Phase 7 (drawn areas, [geo-protocol.md](geo-protocol.md)) needs the `geo_*` files in the dataset and its own workloads:

    cd generator && uv run python -m promise_gen geo M --seed 42           # dark stores, areas, buyer points
    cd harness   && uv run python -m promise_harness workload M --seed 42 --geo
                    uv run python -m promise_harness expected M --seed 42 --geo
                    uv run python -m promise_harness golden-dataset          # also writes data/generated/golden-geo

A geo run is `run <candidate> M --geo`: workloads from `M-7-geo`, both golden sets, and area events in W2. Results go to `results/<candidate>/M-7-geo/`; the summary adds the area change lag and its gate.

## What a run does

1. **Checklist** (protocol section 9): mains power and Wi-Fi are read from the system and printed; closing other apps can't be checked, so the run waits for Enter (`--yes` skips the wait and records it as assumed).
2. **Versions**: machine, OS, Python, uv, Go, Rust, Docker, the repository commit and whether it has uncommitted changes, and the candidate's own `versions` from `candidate.json`.
3. **Build** the load generator and the candidate.
4. **Golden cases**: candidate started on `data/generated/golden`, checked through the interface ([correctness.md](correctness.md)).
5. **W1**, on a fresh start: the correctness sample first (5,000 at M, 2,000 at L, against the oracle's answers), then the rate ladder: each offered rate 3 times (60 s warm-up, 5 min measured), median p99, stop after the first rate whose median p99 is over twice the gate.
6. **W2**, 3 times, each on a fresh start: stock events on their ×10 schedule, W1 at 100 req/s in the background, probes ([workloads.md](workloads.md)).
7. **W3**, 3 times, each on a fresh start: the post carrier's new tables submitted 2 minutes into W1 at 100 req/s.

Every start is also a **W4** sample: 7 per run. A failed golden case or sampled query stops the run there: an incorrect candidate's numbers don't count (protocol section 5). The no-op candidate only gets W1: that's the calibration of the harness.

## Measurements (protocol section 6)

| Metric | How |
|---|---|
| Latency, throughput | `harness/loadgen`: open loop, latency from the scheduled send time, HDR histograms |
| Steady-state memory | RSS of the started process and all its descendants (`ps`, every 0.5 s) plus `docker stats` of the candidate's containers (every 5 s), summed; the largest sample while W1 runs at 100 req/s |
| Freshness lag | per W2 probe: time from sending the event's batch to the first answer showing the new state; p50, p99 (nearest rank; a probe never seen within 30 s counts as infinite), max. A probe starts asking once every earlier batch has been sent, every 100 ms, and keeps asking 3 more times after the change to check it stays |
| Rate change propagation | time from submitting the tables until the last W3 probe shows its new page (probes asked every 0.5 s, timeout 15 min); W1 p99 inside that window from the load generator's per-request log, next to the p99 before it |
| Cold build | from starting the process to the first correct answer (the first sampled query, checked); peak memory meanwhile; size of the `{work}` directory |

How late the W2 sender ran against its schedule is recorded too (`sender_late_s`): a candidate that's slow to accept events delays its own events, and lag is measured from the actual send.

## Results

`results/<candidate>/<scale>-<seed>/<UTC time>/`:

| File | |
|---|---|
| `env.json` | machine, checklist, versions |
| `golden.json`, `correctness.json` | checks, every failure with a diff |
| `w1/<rate>-<n>.json` | load generator result per run, memory included |
| `w2-<n>/`, `w3-<n>/` | per repetition: probes, background W1, request logs |
| `w4.json` | every start |
| `summary.json`, `summary.md` | gates, ladder, medians with min and max |
| `*.log` | the candidate's output per start, and its build |

`--quick` shortens everything (two rates, 20 s runs, one repetition, W2 and W3 schedules ×6 faster) to try a candidate during development. Quick runs are marked in every file, are never in the report, and aren't committed.

## Checked on the oracle candidate

A quick run of the oracle candidate on S goes through every phase: golden 32/32, correctness 200/200, W1 at 25 and 100 req/s, W2 with every probe going from the old to the new state (lag p99 0.16 s), W3 with every probe showing the new tables, 3 cold starts, and no wrong answer anywhere. The first try did report wrong answers, and the harness was at fault: the W2 sender had fallen minutes behind schedule against a saturated candidate, while probes started asking on the schedule's time and saw an older state of the SKU that happened to equal the new one. Probes now start when every earlier batch has actually been sent.

A second harness artifact showed up with C-go (#24): W3 reported 5 s of propagation for a swap the candidate logged as 30 ms. Each of 16 workers watched one probe until it confirmed (three answers, half a second apart), so the last probes were first asked seconds after the submit, and that wait counted as lag. Every round now asks all pending probes in parallel; the same run reports 0.65 s, the polling resolution.
