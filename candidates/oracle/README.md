# Oracle candidate

Not a contestant. The candidate interface served by the reference rules (`promise_harness.expected`, built on `promise_ref.batch`), so it is correct by construction and slow (tens of ms per query at M, about a second at L, one request at a time).

It exists to test the harness end to end: the correctness checker must pass it, and must fail it when an answer is tampered with (`harness/tests/test_check.py`).
