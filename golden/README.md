# Golden cases

Hand-written cases with expected answers derived from [docs/domain.md](../docs/domain.md), never from an implementation's output. Each case's `why` shows the derivation, so a reviewer can check it without running anything.

Every implementation, the oracle and each candidate, must pass all of them. Format: [docs/dataset-format.md](../docs/dataset-format.md).

The dataset is tiny on purpose: five locations in São Paulo, Campinas and Manaus, four services and nine SKUs, each placed to exercise one rule (cutoffs, the three holiday layers, Saturday work, time zones, cubic weight, band limits, restricted ranges, zero stock, and every tie-break).

When adding a case, also check it catches the bug it targets: break that rule in the oracle on a scratch copy and see the case fail.

**Drawn areas (Phase 7)** have their own set in [`geo/`](geo): three locations, one postal and one drawn service, four areas (two squares, a third square with a slower row, and a concave C shape), and cases on edges, vertices, a millionth of a degree outside, in the concave notch, in overlapping rings, after a cutoff, past a band limit, without a point, and before and after an area event. `reference/tests/test_golden_geo.py` also breaks three rules on purpose (boundary counted outside, bounding box instead of the shape, price before transit) and checks that cases fail.
