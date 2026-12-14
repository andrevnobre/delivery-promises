# delivery-promises

A study project: what is the fastest way to answer "can this product reach this postal code, and by when?" for millions of products and every region of a country, fast enough to filter and sort product listings and search results?

The core is country-agnostic; Brazil is the first country, with fully synthetic data.

## The problem

Big e-commerce platforms let shoppers enter a postal code and then only show products that can be delivered there, or sort by fastest delivery. Some estimate dates from carrier tables, others learn them from past shipments.

The naive version is a matrix of products × postal codes. Brazil has around a million postal codes and a large catalog has millions of SKUs, so that matrix is never going to fit. The answer depends on things that change at very different speeds: stock moves every minute, carrier rate tables change every few weeks, the map of postal codes almost never changes.

This repo tries a few ways to split the problem along those lines, implements them, and measures them against each other under criteria written down before any results.

## What's in scope

- Filtering and sorting product lists and search results by delivery promise for one postal code.
- Two kinds of promise: deterministic (carrier tables + business-day calendar) and statistical (learned from delivery history).
- Cart quotes and checkout are out of scope.

## Status

Phase 0 is done: domain spec, a slow and correct reference implementation, hand-written golden cases and postal zones. Next is Phase 1, the synthetic data generator. See [PLAN.md](PLAN.md).

## License

Apache-2.0
