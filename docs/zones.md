# Postal zones

A **zone** is a set of postal keys that every query treats the same way. Candidates precompute per zone instead of per postal code. Reference code: [`reference/src/promise_ref/zones.py`](../reference/src/promise_ref/zones.py).

## Definition

Two keys are in the same zone when, at both:

1. every rate table offers the same rows: same weight bands, prices and transit days. Rows of a service whose `restricted` ranges cover the key don't count, because they can never be used there;
2. *(full zones only)* the destination area has the same time zone and the same set of holidays.

Condition 2 is optional. A query has a single destination, so its time zone and holidays can be applied at query time, once per (location, service) pair. Without it you get **carrier-only zones**. Both variants are built and measured; which one a candidate uses is its choice.

A zone can be several intervals that aren't next to each other. Keys in no area are in no zone: they are errors, not zones.

## Algorithm

A sweep over every range boundary:

1. Every range (area, restricted range, rate row) adds an item at `start` and removes it at `end + 1`.
2. Walk the sorted boundary points, keeping the set of active items. Between two points, nothing changes: that's an **elementary interval**, and the active set gives its signature.
3. Merge neighbouring intervals with equal signatures, then number distinct signatures as zones.
4. Lookup is a binary search over interval starts: key → interval → zone.

Cost: O(R log R) for R ranges, plus the size of the signatures.

## How it's checked

- On 25 random datasets with a small key space, **every key** is compared with a brute-force signature (scan all areas, rows and restricted ranges). Same signature ⇔ same zone, for both variants. That proves zones are exact (never merge keys that differ) and minimal (never split keys that don't).
- Merged intervals are maximal: no two touching intervals share a zone.
- On the golden dataset, the oracle gives the same promise for the first, middle and last key of every interval of a zone, for every SKU, at three different times.
- Four deliberate bugs in the zoning code were each caught.

## Toy measurement

`uv run python reference/scripts/zone_count.py`. Toy data, **not** the Phase 1 generator: 5,570 municipalities as random cuts of the CEP space, 20 origins, 2 weight bands, carriers on simple grids, transit time from the distance between first CEP digits with 10% noise per range, 1–2 municipal holidays per municipality drawn from 40 dates.

| carriers | rows | boundary intervals | merged intervals | zones (with area) | zones (carriers only) | build time |
|---|---:|---:|---:|---:|---:|---:|
| A | 3,960 | 5,668 | 5,632 | 4,933 | 90 | 0.0 s |
| A+B | 43,560 | 6,559 | 6,505 | 6,405 | 912 | 0.1 s |
| A+B+C | 266,360 | 6,559 | 6,538 | 6,536 | 6,180 | 0.5 s |
| A+B+C+D | 342,360 | 8,268 | 8,214 | 8,185 | 7,878 | 0.6 s |
| A+B+C+D+E | 462,360 | 11,267 | 11,157 | 11,122 | 10,923 | 0.9 s |

Carriers: A national by 2-digit prefix, B national by 3-digit prefix, C by municipality, D regional by 4-digit prefix, E random cuts with 200 restricted ranges.

What it suggests, to be confirmed on Phase 1 data:

- **Zones are cheap.** About 11 thousand zones over a space of a hundred million keys, built in under a second in Python.
- **With full zones, the floor is roughly one zone per municipality**, because municipal holidays make almost every municipality its own class. It's below 5,570 here only because the toy draws holidays from just 40 dates.
- **Carrier-only zones help only while every carrier is coarse.** With A+B there are 912 instead of 6,405. As soon as one carrier prices by municipality (C), carrier-only zones are about as many as municipalities anyway.
- **The count grows with the number of distinct ways carriers slice the country, not with the number of rows.** Going from A+B to A+B+C adds 220 thousand rows but no new boundaries, because C's ranges coincide with the area boundaries.
