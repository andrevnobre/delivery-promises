# Domain spec

This document defines what a correct answer is. Every implementation (the oracle and every candidate) must return the same answers for the same inputs. It says nothing about how to compute them fast: zones, weight classes and precomputed tables are implementation details and live elsewhere.

Nothing here is specific to one country. What changes between countries is isolated in a **country adapter** (section 1). Brazil is the first adapter and is used in the examples.

All quantities are integers: grams, centimetres, minor currency units (cents), days. Times are instants in UTC; local dates and times come from IANA time zones.

## 1. Geography

### Postal codes and postal keys

Carriers price by ranges or prefixes of postal codes. To treat every country the same way, each postal code is turned into a **postal key**: an integer such that the order of keys matches the order of postal codes. A **postal range** is a closed interval of keys `[start, end]`. A prefix is also a range.

The country adapter defines:

- `normalize(raw) → code`: canonical form, or an error if the code is malformed;
- `encode(code) → key`: order-preserving integer.

Two encodings cover most countries:

- **Numeric codes** (Brazil, Portugal, Germany, US): remove separators and read the digits as an integer. Brazil: `01310-100` → `1310100`. Portugal: `4000-123` → `4000123`.
- **Alphanumeric codes** (UK, Canada, Netherlands): uppercase, right-pad to the country's maximum length with a padding symbol, and read the result as a base-37 number: padding = 0, `0`–`9` = 1–10, `A`–`Z` = 11–36. The padding symbol must sort below `0`: padding with `0` would give `W1` and `W10` the same key. A prefix `P` covers the range from `P` padded with the padding symbol to `P` padded with `Z`.

  Where the code has parts of variable length, the adapter pads each part to a fixed width before encoding, so the hierarchy survives. UK example: the outward code (2 to 4 characters) is padded to 4, then the inward code (3) follows.

Where only part of a code is hierarchical (Ireland's Eircode: only the first three characters), the adapter encodes that part only.

### Administrative areas

Areas form a tree whose root is the country. Depth varies by country.

| Field | Notes |
|---|---|
| `id` | Brazil: state code (UF) for states, 7-digit IBGE code for municipalities |
| `parent` | empty for the root |
| `time_zone` | IANA name, optional. An area without one takes its nearest ancestor's |
| `postal_ranges` | leaves only |

Brazil: country > state > municipality. Portugal would be country > district > municipality (concelho).

Every postal key belongs to **at most one** leaf. A key that belongs to none does not exist; asking for it is an error, not "undeliverable". The leaf containing the destination key is the **destination area**.

## 2. Calendars

### Holidays

A holiday is `(date, area)`, attached to any node of the tree. A date is a **holiday at leaf M** if it is attached to M or to any of M's ancestors. In Brazil this gives the national, state and municipal layers.

### Location business day

A date is a business day for location L if its weekday is in L's `working_weekdays` and it is not a holiday at L's area.

### Carrier working day

Each carrier service has `working_weekdays` (usually Monday to Friday; some include Saturday, and some countries rest on Friday and Saturday). A date is a **carrier working day** if its weekday is in that set and it is not a holiday attached to the root (a national holiday).

## 3. Locations

Anywhere that ships an order: a distribution centre, a store that ships (ship-from-store) or a marketplace seller. They all follow the same rules.

| Field | Notes |
|---|---|
| `id` | |
| `kind` | `dc`, `store` or `seller`. Informational only |
| `area` | a leaf; gives its holidays and time zone |
| `working_weekdays` | e.g. Monday to Saturday |
| `cutoff` | local time of day. Orders at or after it start counting from the next business day |
| `handling_days` | business days between the start day and handing the parcel to the carrier. May be 0 |
| `priority` | integer, lower is preferred. Only used to break ties |

## 4. Carrier services and rate tables

### Service

A carrier offers one or more services (e.g. "standard" and "express"). Each service has:

| Field | Notes |
|---|---|
| `id` | |
| `carrier` | |
| `currency` | ISO 4217 code of its prices |
| `method` | the delivery method shown to the shopper: `same_day`, `express` or `standard` |
| `working_weekdays` | see carrier working day |
| `cubic_divisor` | cm³ per kg used for cubic weight, e.g. 6000 |
| `restricted` | postal ranges where the service does not deliver, whatever the rate table says |

All services in a dataset quote prices in one currency. A dataset that mixes currencies is rejected.

### Rate table

A service has **at most one rate table per origin location**. No table means the service does not ship from that location.

Each row is:

| Field | Notes |
|---|---|
| `key_start`, `key_end` | closed postal range |
| `weight_min`, `weight_max` | grams, half-open `(weight_min, weight_max]`; the first band starts at 0 |
| `price` | minor currency units |
| `transit_days` | carrier working days. May be 0 (delivered on the dispatch day) |

Rows of one table must not overlap: for any key and weight there is at most one row. A table that breaks this is invalid and is rejected when loaded. A key or weight with no matching row is not served.

## 5. SKUs and stock

| Field | Notes |
|---|---|
| `id` | |
| `weight` | grams |
| `length`, `width`, `height` | cm |

**Billable weight** for service S: `max(weight, ceil(length × width × height × 1000 / S.cubic_divisor))`, in grams. It depends on the service, because divisors differ.

**Stock** is `available(sku, location)`, an integer. A location **has stock** of a SKU when it is at least 1. Everything in this spec is for one unit of one SKU.

## 6. Delivery options

Given a SKU, a destination postal key `k` (in destination area `M`) and an instant `now`, a **delivery option** exists for every pair (location L, service S) where:

1. L has stock of the SKU;
2. S has a rate table for origin L;
3. `k` is not in any of S's `restricted` ranges;
4. the table has a row covering `k` and the billable weight for S.

### Delivery date

1. **Start day.** Take `now` in L's time zone. If that date is a business day for L and the local time is before `cutoff`, the start day is today. Otherwise it is the next business day for L.
2. **Ready day.** Move forward `handling_days` business days for L from the start day.
3. **Dispatch day.** The ready day if it is a carrier working day for S, otherwise the next carrier working day.
4. **Arrival day.** Move forward `transit_days` carrier working days from the dispatch day.
5. **Delivery date.** The arrival day if it is not a holiday at M, otherwise the next carrier working day that is not a holiday at M.

"Move forward n days" means take the next qualifying day, n times. With n = 0 the day does not change.

Holidays at the destination only affect the last day: a parcel in transit is not delayed by a holiday in a town it passes through.

## 7. The promise

### Per method

For each method (`same_day`, `express`, `standard`), the **best option** is the one with:

1. the earliest delivery date; then
2. the lowest price; then
3. the lowest location `priority`; then
4. the lowest location `id`, then the lowest service `id`.

A method with no options is absent from the promise.

### Tier

The **tier** of a delivery date is the number of calendar days between `now`'s date in the **destination area's** time zone and the delivery date: 0 is "today", 1 is "tomorrow", and so on. Tiers from 10 on are reported as `10` ("10 or more days").

The SKU's **best tier** for the destination is the smallest tier across its methods. A SKU with no options is **undeliverable** there.

### Time dependence

The answer depends on `now`. It only changes at a few instants: midnight in any relevant time zone, and any location's cutoff. Between two of those it is constant. A precomputed answer must therefore say until when it is valid, and every implementation must answer for the `now` it is given.

## 8. Listing query

The query a listing or search page sends:

| Input | Notes |
|---|---|
| `skus` | ordered list of candidate SKUs, as returned by search or category browsing (relevance order) |
| `postal_code`, `now` | the raw code; the country adapter normalizes and encodes it |
| `max_tier` | optional: keep only SKUs whose best tier is ≤ this |
| `methods` | optional: keep only SKUs with at least one of these methods (the best tier is then taken over these methods only) |
| `sort` | `relevance` (input order) or `fastest` (best tier ascending, then input order) |
| `offset`, `limit` | pagination |

Output:

- the page: for each SKU, its best tier and, per method, tier and price (only the methods in `methods`, when it is set);
- `total`: how many SKUs pass the filters;
- `tier_counts`: for each tier 0 to 10, how many of the SKUs that pass the `methods` filter (ignoring `max_tier`) have that best tier. This is what feeds a filter like "arrives tomorrow (1,240)".

A candidate list that repeats a SKU, or names one that does not exist, is an error.

Undeliverable SKUs never appear in the output when `max_tier` or `methods` is set. Without either, they stay, with no tier, after every deliverable SKU when sorting by `fastest`.

## 9. Statistical promise

Phase 4 replaces `transit_days` with a value learned from delivery history (a quantile of observed transit times per service, origin and destination area). Everything else in this spec stays the same. It is defined in full in Phase 4.

## 10. Out of scope

- Carts, quantities above 1, splitting an order across locations
- Pickup points and scheduled delivery
- Polygons with holes, travel-time areas (isochrones), delivery slots within a day
- Carrier capacity, location capacity, stock reservations
- Freight price rules (free shipping, discounts); price is only a tie-break here

## 11. Drawn delivery areas (Phase 7)

Some services aren't priced by postal ranges: a store draws its area on a map. Rules frozen in [geo-protocol.md](geo-protocol.md); reference code in `promise_ref.drawn` and `promise_ref.oracle`.

### Geometry

- Coordinates are integers: latitude and longitude in millionths of a degree.
- A **drawn area** is a simple polygon: one ring of at least 3 vertices, no repeated vertex, no two edges touching except consecutive ones at their shared vertex. Edges are straight lines in (longitude, latitude); the ring closes from the last vertex to the first.
- A point is **inside** an area if it is in the polygon's interior **or on its boundary**. With integer coordinates this is decided exactly (orientation tests on products of integers).
- A radius is not a shape of its own: data that means "r km around a point" is given as a polygon.

### Drawn services

- A service is **postal** (section 4) or **drawn**, never both. A drawn service has no restricted ranges.
- A drawn service's rate table for an origin has rows of `area`, `weight_min`, `weight_max`, `price`, `transit_days`. **Rows may overlap.**
- A listing query may carry a **point**. Condition 4 of section 6 becomes, for a drawn service: some row's area contains the point and its band holds the billable weight. Without a point, drawn services offer no options. A point that isn't two integers within ±90,000,000 / ±180,000,000 is an error (`invalid_point`).
- Among the rows that hold the point and the weight, the one used has the **fewest transit days, then the lowest price, then the lowest area id**.
- The postal code still gives the destination area: its time zone, holidays and tiers. The point is trusted as given.
- An **area event** replaces an area's polygon from the moment it is accepted, like a stock event (`now` doesn't select a past shape).

Everything else (delivery dates, best option, tiers, listing) is sections 6 to 8 unchanged.

## Worked example (Brazil)

`now` is Monday 2027-03-08, 10:00 in `America/Sao_Paulo`. A DC in São Paulo works Monday to Friday, cutoff 14:00, `handling_days` 1. A standard service works Monday to Friday, and its row for the destination has `transit_days` 2. No holidays.

1. Start day: Monday (business day, 10:00 is before 14:00).
2. Ready day: Monday + 1 business day = Tuesday.
3. Dispatch day: Tuesday (carrier working day).
4. Arrival day: Tuesday + 2 carrier working days = Thursday 2027-03-11.
5. Delivery date: Thursday (no holiday at the destination).

Tier: from Monday 2027-03-08 to Thursday 2027-03-11 is **3**.

At 14:00 the same day, the start day becomes Tuesday and the tier becomes 4.
