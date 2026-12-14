# Domain spec

This document defines what a correct answer is. Every implementation (the oracle and every candidate) must return the same answers for the same inputs. It says nothing about how to compute them fast: zones, weight classes and precomputed tables are implementation details and live elsewhere.

All quantities are integers: grams, centimetres, cents (BRL), days. Times are instants in UTC; local dates and times come from IANA time zones.

## 1. Geography

### CEP

A CEP is an 8-digit postal code, handled as an integer from `0` to `99_999_999`. Leading zeros are not significant (`01310-100` is `1310100`). A **CEP range** is a closed interval `[start, end]`.

### Municipality

| Field | Notes |
|---|---|
| `ibge_code` | 7-digit IBGE code, the key |
| `state` | two-letter state code (UF) |
| `time_zone` | IANA name, e.g. `America/Sao_Paulo`, `America/Manaus` |
| `cep_ranges` | one or more CEP ranges |

Every CEP belongs to **at most one** municipality. A CEP that belongs to none does not exist; asking for it is an error, not "undeliverable".

## 2. Calendars

### Holidays

A holiday is `(date, scope)`, where scope is `national`, a state (`UF`) or a municipality (`ibge_code`). A date is a **holiday at municipality M** if it is a national holiday, a holiday of M's state, or a holiday of M.

### Location business day

A date is a business day for location L if its weekday is in L's `working_weekdays` and it is not a holiday at L's municipality.

### Carrier working day

Each carrier service has `working_weekdays` (for most, Monday to Friday; some include Saturday). A date is a **carrier working day** if its weekday is in that set and it is not a national holiday.

## 3. Locations

Anywhere that ships an order: a distribution centre, a store that ships (ship-from-store) or a marketplace seller. They all follow the same rules.

| Field | Notes |
|---|---|
| `id` | |
| `kind` | `dc`, `store` or `seller`. Informational only |
| `municipality` | gives its state and time zone |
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
| `method` | the delivery method shown to the shopper: `same_day`, `express` or `standard` |
| `working_weekdays` | see carrier working day |
| `cubic_divisor` | cm³ per kg used for cubic weight, e.g. 6000 |
| `restricted` | CEP ranges where the service does not deliver, whatever the rate table says |

### Rate table

A service has **at most one rate table per origin location**. No table means the service does not ship from that location.

Each row is:

| Field | Notes |
|---|---|
| `cep_start`, `cep_end` | closed CEP range |
| `weight_min`, `weight_max` | grams, half-open `(weight_min, weight_max]`; the first band starts at 0 |
| `price` | cents |
| `transit_days` | carrier working days. May be 0 (delivered on the dispatch day) |

Rows of one table must not overlap: for any CEP and weight there is at most one row. A table that breaks this is invalid and is rejected when loaded. A CEP or weight with no matching row is not served.

## 5. SKUs and stock

| Field | Notes |
|---|---|
| `id` | |
| `weight` | grams |
| `length`, `width`, `height` | cm |

**Billable weight** for service S: `max(weight, ceil(length × width × height × 1000 / S.cubic_divisor))`, in grams. It depends on the service, because divisors differ.

**Stock** is `available(sku, location)`, an integer. A location **has stock** of a SKU when it is at least 1. Everything in this spec is for one unit of one SKU.

## 6. Delivery options

Given a SKU, a destination CEP `c` (in municipality `M`) and an instant `now`, a **delivery option** exists for every pair (location L, service S) where:

1. L has stock of the SKU;
2. S has a rate table for origin L;
3. `c` is not in any of S's `restricted` ranges;
4. the table has a row covering `c` and the billable weight for S.

### Delivery date

1. **Start day.** Take `now` in L's time zone. If that date is a business day for L and the local time is before `cutoff`, the start day is today. Otherwise it is the next business day for L.
2. **Ready day.** Move forward `handling_days` business days for L from the start day.
3. **Dispatch day.** The ready day if it is a carrier working day for S, otherwise the next carrier working day.
4. **Arrival day.** Move forward `transit_days` carrier working days from the dispatch day.
5. **Delivery date.** The arrival day if it is not a holiday at M, otherwise the next carrier working day that is not a holiday at M.

"Move forward n days" means take the next qualifying day, n times. With n = 0 the day does not change.

Destination holidays only affect the last day: a parcel in transit is not delayed by a holiday in a town it passes through.

## 7. The promise

### Per method

For each method (`same_day`, `express`, `standard`), the **best option** is the one with:

1. the earliest delivery date; then
2. the lowest price; then
3. the lowest location `priority`; then
4. the lowest location `id`, then the lowest service `id`.

A method with no options is absent from the promise.

### Tier

The **tier** of a delivery date is the number of calendar days between `now`'s date in the **destination's** time zone and the delivery date: 0 is "today", 1 is "tomorrow", and so on. Tiers from 10 on are reported as `10` ("10 or more days").

The SKU's **best tier** for the CEP is the smallest tier across its methods. A SKU with no options is **undeliverable** to that CEP.

### Time dependence

The answer depends on `now`. It only changes at a few instants: midnight in any relevant time zone, and any location's cutoff. Between two of those it is constant. A precomputed answer must therefore say until when it is valid, and every implementation must answer for the `now` it is given.

## 8. Listing query

The query a listing or search page sends:

| Input | Notes |
|---|---|
| `skus` | ordered list of candidate SKUs, as returned by search or category browsing (relevance order) |
| `cep`, `now` | |
| `max_tier` | optional: keep only SKUs whose best tier is ≤ this |
| `methods` | optional: keep only SKUs with at least one of these methods (the best tier is then taken over these methods only) |
| `sort` | `relevance` (input order) or `fastest` (best tier ascending, then input order) |
| `offset`, `limit` | pagination |

Output:

- the page: for each SKU, its best tier and, per method, tier and price;
- `total`: how many SKUs pass the filters;
- `tier_counts`: for each tier 0 to 10, how many of the SKUs that pass the `methods` filter (ignoring `max_tier`) have that best tier. This is what feeds a filter like "arrives tomorrow (1,240)".

Undeliverable SKUs never appear in the output when `max_tier` or `methods` is set. Without either, they stay, with no tier, after every deliverable SKU when sorting by `fastest`.

## 9. Statistical promise

Phase 4 replaces `transit_days` with a value learned from delivery history (a quantile of observed transit times per service, origin and destination area). Everything else in this spec stays the same. It is defined in full in Phase 4.

## 10. Out of scope

- Carts, quantities above 1, splitting an order across locations
- Pickup points and scheduled delivery
- Carrier capacity, location capacity, stock reservations
- Freight price rules (free shipping, discounts); price is only a tie-break here

## Worked example

`now` is Monday 2027-03-08, 10:00 in `America/Sao_Paulo`. A DC in São Paulo works Monday to Friday, cutoff 14:00, `handling_days` 1. A standard service works Monday to Friday, and its row for the destination has `transit_days` 2. No holidays.

1. Start day: Monday (business day, 10:00 is before 14:00).
2. Ready day: Monday + 1 business day = Tuesday.
3. Dispatch day: Tuesday (carrier working day).
4. Arrival day: Tuesday + 2 carrier working days = Thursday 2027-03-11.
5. Delivery date: Thursday (no holiday at the destination).

Tier: from Monday 2027-03-08 to Thursday 2027-03-11 is **3**.

At 14:00 the same day, the start day becomes Tuesday and the tier becomes 4.
