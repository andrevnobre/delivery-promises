# Tuning log

Protocol sections 3 and 10: each candidate gets one working session of tuning on seed 7, at M and L. Every optimization tried is logged here with numbers before and after, kept or not. At the end, each candidate's configuration is frozen at a recorded commit. Seed 42 is measured once after that, in Phase 5.

## Before tuning: what touched seed 42

Seed 42 is for measurement only. During development (#21 to #27), seed 42 was used in these ways, listed so a reader can judge them:

- **Correctness checks.** The libraries and candidates were checked against the expected answers of S-42, M-42 and L-42 (every query equal), and against the W2 and W3 probes of S-42. These checks only say right or wrong, but they're still a look at the data.
- **One performance change was guided by seed 42 timings.** In `lib/go` (#22), the one-thread p99 over the L-42 correctness queries went from 92 ms to 26 ms after two changes: an atomic bitset instead of a lock per SKU, and a compact first pass. A profile on L-42 pointed at both. The same timings on L-7 would have pointed at the same code, but that wasn't checked first.
- **Quick runs** (development runs, never reported) of C-go, C-rust, A and B on S-42, and of C-go and B on M-42.
- **A partial full run of C-go on M-42** (golden, correctness, and W1 up to 200 req/s) was started by mistake as the "full M run completes" check of #24. It was stopped and its results deleted unread beyond the progress lines. The check runs on M-7 instead.

To keep this from happening again, the runner now defaults to seed 7, and refuses seed 42 without `--final` and in quick runs.

## C-go

## C-rust

## A (S only, amendment 3)

## B
