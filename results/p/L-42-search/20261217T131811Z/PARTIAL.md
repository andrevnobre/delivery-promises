# p · L-42 · search · partial run

The run stopped before W3, so there is no `summary.json`. Between W2 and W3 the harness resets the search stand-in. The search was still tripping its parent circuit breaker after W2's load and answered 429, and the harness didn't retry, so it stopped (#42). The harness now retries a 429 (`search_standin.request`). The run was not repeated: seed 42 is measured once, the verdict doesn't depend on W3, and André agreed on 2026-12-17.

What ran, on the frozen commit (46d73bd's code; the run's commit is in `env.json`):

| | |
|---|---|
| Golden cases | 32/32 |
| Correctness | 2,000/2,000 |
| W1 25 req/s, 3 repetitions | p99 432, 385, 387 ms; errors 75, 4,298, 4,124 of 8,991. Over twice the gate, so the ladder stopped there |
| Search per query (25 req/s) | p50 63–66 ms in the search; 6.7 MB to and from it |
| W2, 3 repetitions | freshness p99 25.0, 13.7, 4.7 s; about 190 probes per repetition counted wrong. Those are answers that failed (the search refused the request, `got null`), not wrong data |
| W3 | not run |

Verdict: **fail** (p99 at 100 req/s not reached; W1 fails at 25 req/s).

The logs are gzipped: the candidate's stderr holds every 429 the search sent.
