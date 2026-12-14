# Dataset and golden case format

Every implementation reads the same JSON, so the golden cases in [`golden/`](../golden) run against the oracle and against every candidate, whatever its language. Field meanings are in [domain.md](domain.md); this page only covers the encoding.

Phase 1 may add a columnar format for the large synthetic datasets. This JSON stays the format for golden cases.

## Dataset

```jsonc
{
  "country": "BR",                       // picks the country adapter
  "areas": [
    {"id": "BR", "parent": null},
    {"id": "SP", "parent": "BR", "time_zone": "America/Sao_Paulo"},
    {"id": "3550308", "parent": "SP", "postal_ranges": [["01000000", "05999999"]]}
  ],
  "holidays": [{"date": "2027-04-21", "area": "BR"}],
  "locations": [
    {"id": "dc-sp", "kind": "dc", "area": "3550308",
     "working_weekdays": ["mon", "tue", "wed", "thu", "fri"],
     "cutoff": "14:00", "handling_days": 1, "priority": 2}
  ],
  "services": [
    {"id": "std-a", "carrier": "carrier-a", "method": "standard",
     "working_weekdays": ["mon", "tue", "wed", "thu", "fri"],
     "cubic_divisor": 6000, "currency": "BRL",
     "restricted": [["53990000", "53999999"]]}
  ],
  "rate_tables": [
    {"service": "std-a", "origin": "dc-sp", "rows": [
      {"from": "01000000", "to": "05999999", "weight_min": 0, "weight_max": 1000,
       "price": 1500, "transit_days": 1}
    ]}
  ],
  "skus": [{"id": "book", "weight": 500, "length": 20, "width": 15, "height": 3}],
  "stock": [{"sku": "book", "location": "dc-sp", "available": 10}]
}
```

- Postal codes are written raw (`"01000000"`, or `"01000-000"`); the country adapter normalizes and encodes them. A range is `[from, to]`, both inclusive.
- Weekdays: `mon` to `sun`. Times: `HH:MM`, local to the location. Dates: ISO `YYYY-MM-DD`.
- Prices are integers in minor units of the service's currency.
- Missing stock rows mean 0.

## Golden cases

`golden/cases.json` has three lists. Every case has a `name` and a `why`: the hand derivation of the expected answer from the spec. `now` is ISO 8601 with an offset.

**`promise_cases`**: `sku`, `postal_code`, `now`, and

```jsonc
"expect": {
  "best_tier": 0,                        // null when undeliverable
  "methods": {                           // only methods with an option
    "same_day": {"date": "2027-03-08", "tier": 0, "price": 1500,
                 "location": "store-campinas", "service": "sameday-d"}
  }
}
```

**`listing_cases`**: `query` with `skus`, `postal_code`, `now` and the optional `max_tier`, `methods`, `sort` (`relevance` by default), `offset` (0), `limit` (48), and

```jsonc
"expect": {
  "total": 2,
  "tier_counts": [1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],   // tiers 0..10
  "page": [{"sku": "book", "best_tier": 0, "methods": {"same_day": {"tier": 0, "price": 1500}}}]
}
```

**`error_cases`**: `kind` (`promise` or `listing`) with the same inputs, and `error`, one of `unknown_postal_code`, `invalid_postal_code`, `unknown_sku`, `duplicate_sku`.

Map these to your language's errors however you like; the code only has to fail with the right kind.
