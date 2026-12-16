# Filtering a 10M-SKU catalog by delivery date: what I measured

*December 2026*

Picture a shopper who types a postal code and asks for "arrives by tomorrow". The listing page then has to know, for every product, whether it can reach that address and when. It also has to sort by the fastest delivery. In a country the size of Brazil, that means millions of products, around a million postal codes and millions of rows of carrier rates. On top of that, stock changes every minute.

The naive approach is a products × postal codes matrix, which can't fit. So I built four other approaches and measured them against each other. All the data is synthetic, and every rule of the test was written down before any result.

## The question

Can you filter and sort a listing by delivery promise:
- under 100 ms at p99 per query;
- with stock changes showing in seconds;
- for 10 million SKUs;
- on one server with 16 GB?

## The four candidates

- **A, OpenSearch with everything precomputed.** Each product stores which postal ranges it reaches, per method and delivery tier.
- **B, OpenSearch with the expansion at query time.** Each product stores only where it is in stock. The query carries "which locations reach this postal code in N days".
- **C-go and C-rust, a small in-memory sidecar.** The same design written in two languages. It splits the problem by how fast each part changes:
  - stock lives in bitmaps per location;
  - delivery tiers live in a small table of (location, zone, weight class);
  - the catalog is sorted once.

## Results

The final measurement used a held-out dataset that wasn't touched during tuning. It ran on a dedicated AWS m7g.4xlarge with 16 cores and 64 GB. The largest scale is 10M SKUs.

| | p99 at 100 req/s | Memory | Stock change visible in | Verdict |
|---|---:|---:|---:|---|
| **C-rust** | **5.5 ms** | **1.7 GB** | 0.01 s | **pass, winner** |
| C-go | 8.5 ms | 3.2 GB | 0.02 s | pass |
| B | 217 ms (at only 25 req/s) | 17 GB | 7.2 s | fail |
| A | failed already at 10k SKUs | – | – | fail |

Both C candidates held 800 req/s, the top of the test, without going near the latency limit. The tie went to the one with lower memory, as the rules said beforehand.

## What I take from it

1. **Split the data by how often it changes.** Stock moves every minute, carrier tables every few weeks, the postal map almost never. Keeping them apart is what made the sidecar fast and cheap. A stock event flips one bit.
2. **Precomputing everything breaks on change, not only on size.** At 10k SKUs, A already had an index of 4.4 GB. A carrier table change took 5.5 minutes to rebuild. During the rebuild some answers came back empty.
3. **A search engine almost makes it at mid scale.** At 1M SKUs, B was fast (19 ms) but used 8.01 GB against an 8 GB limit. It failed by 10 MB. I didn't retune it after seeing the held-out data, because that would turn the test into tuning.
4. **Write the rules first.** The protocol was frozen before any code existed. Every later change is a dated amendment, and every optimization I tried is logged, kept or not. Without that, the B result above would have been easy to "fix".

## Caveats

- One machine, with the load generator on the same host.
- The numbers compare the candidates with each other. They are not capacity figures for production.
- The data is synthetic: a generated Brazil with the real 5,571 municipalities and state postal blocks, but invented products, stock and carriers.
- Claude wrote all the candidates, under a fairness section in the protocol: the same time box for tuning each one, and a log of every optimization tried.

## Links

- Full report: [docs/results.md](results.md)
- The rules, frozen before any result: [docs/benchmark-protocol.md](benchmark-protocol.md)
- Tuning log: [docs/tuning-log.md](tuning-log.md)
- How to run it yourself: [docs/running.md](running.md)
