# Correctness checking

How protocol section 5 is checked. A candidate's performance numbers count only if every check passes; one wrong answer is a failure.

    uv run python -m promise_harness golden-dataset                       # once
    uv run python -m promise_harness expected M --seed 42                 # once per workload
    uv run python -m promise_harness check --target http://127.0.0.1:8080 --golden
    uv run python -m promise_harness check --target http://127.0.0.1:8080 --workloads M-42 --out report.json

Exit code 0 when everything passed. The report lists every failure with its query and a readable diff, one line per differing field:

    correctness/1234  {"category": "c-00000012", "postal_code": "01310100", ...}
      page[3].methods.express.price: expected 2890, got 2900
      tier_counts[1]: expected 812, got 811

## 1. Golden cases

The golden cases (`golden/cases.json`, derived by hand) use a JSON dataset and explicit SKU lists; candidates read Parquet and answer category listings. `golden-dataset` writes the golden dataset as Parquet (format 2) to `data/generated/golden/`, with two categories:

- `c-00000000`: the SKUs every listing case uses, in their order (ghost, pillow, book, phone);
- `c-00000001`: the others.

The cases are restated as `/listing` requests (`promise_harness.golden.golden_checks`):

| Golden case | Through the interface | Compared |
|---|---|---|
| 7 listing cases | same query on `c-00000000` | the whole output |
| 22 promise cases | the SKU's category, unfiltered, relevance, limit 1000 | that SKU's item: best tier, tier and price per method |
| 2 postal code errors, plus an unknown category | listing on `c-00000000` | status 400 and the error code |

Dates, locations and services of a promise aren't in the interface's output, so promise cases check what is. `unknown_sku` and `duplicate_sku` can't be expressed as a category listing and stay oracle-only.

The candidate is started on `data/generated/golden` for this check.

## 2. Sampled queries

`correctness.jsonl` in each workload (5,000 at M, 2,000 at L) against `expected.jsonl`, computed once per workload. Exact match on the parsed JSON: page (SKUs, best tiers, tiers and prices per method), `total`, `tier_counts`, status and error code.

Expected answers come from the **batch oracle** (`promise_ref.batch`). The oracle takes about 7 ms per promise, and an average query at M covers about 3,600 SKUs: 25 s a query, 35 hours for the sample. The batch oracle applies the same rules with the same comparison tuples, but does per query what doesn't depend on the SKU (rate rows covering the key, each row's delivery date and tier), then per SKU only looks at its stocked locations; the filter, count, sort and slice are the oracle's own `assemble`. About 60 ms a query at M.

It's a second implementation of the rules, so it's checked against the oracle:

- golden dataset: every SKU × three keys per postal range × 100 instants over two weeks, plus every golden listing case (reference tests);
- generated M: 3,000 random (SKU, postal code, time) promises, all equal;
- generated S: 150 correctness-sample listings, compared whole with `oracle.listing`.

## 3. Scale L

The batch oracle handles L too (`promise_harness.expected.Expectations` keeps the data as Arrow and numpy columns and filters rate rows per query). So at L, as at M, every candidate is compared with the oracle's answers on all 2,000 queries (protocol amendment 2). Candidates are also compared with each other, as an extra signal.

## 4. During W2 and W3

`check.judge_probe` reads the sequence of answers to one probe: before the change becomes visible, every answer must equal the expected `before`; from the first answer equal to `after`, every answer must equal `after`. An answer that matches neither, or goes back to `before`, is a correctness failure. The first `after` gives the lag. The probe loop itself is part of the measurements (#19).

## The oracle candidate

`candidates/oracle` serves the interface with the same `Expectations`, so it's correct by construction. It isn't a contestant; it tests the harness end to end (`harness/tests/test_check.py`): the checker passes it on the golden cases and the S sample, fails it with a readable diff when one price is changed by 10 cents, and W2 and W3 replayed over HTTP make every probe go from `before` to `after`.

Writing the golden dataset as Parquet found one bug on the way: holiday dates written as text were silently ignored by the loader. The loader now rejects a text date column.

## Cost of the expected answers

Computed once per workload, on the test machine:

| | Queries | Time | Per query | Peak memory |
|---|---:|---:|---:|---:|
| M (seeds 42, 7) | 5,000 | 5.7 / 5.9 min | 68–71 ms | 0.7 GB |
| L (seeds 42, 7) | 2,000 | 24.9 / 25.9 min | 0.75–0.78 s | 5.3–5.5 GB |
