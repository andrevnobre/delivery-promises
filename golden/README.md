# Golden cases

Hand-written cases with expected answers derived from [docs/domain.md](../docs/domain.md), never from an implementation's output. Each case's `why` shows the derivation, so a reviewer can check it without running anything.

Every implementation, the oracle and each candidate, must pass all of them. Format: [docs/dataset-format.md](../docs/dataset-format.md).

The dataset is tiny on purpose: five locations in São Paulo, Campinas and Manaus, four services and nine SKUs, each placed to exercise one rule (cutoffs, the three holiday layers, Saturday work, time zones, cubic weight, band limits, restricted ranges, zero stock, and every tie-break).

When adding a case, also check it catches the bug it targets: break that rule in the oracle on a scratch copy and see the case fail.
