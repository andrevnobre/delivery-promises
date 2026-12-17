# Dataset and golden case format

Every implementation reads the same JSON, so the golden cases in [`golden/`](../golden) run against the oracle and against every candidate, whatever its language. Field meanings are in [domain.md](domain.md); this page only covers the encoding.

There are two encodings: **JSON** for small, hand-written datasets (the golden cases) and **Parquet** for the generated ones. They hold the same things.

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
- Phase 7 adds two optional lists: `"drawn_areas": [{"id": "a-inner", "lat": [...], "lng": [...]}]` (integer millionths of a degree, one simple polygon each) and `"drawn_tables": [{"service": "quick", "origin": "dark-a", "rows": [{"area": "a-inner", "weight_min": 0, "weight_max": 10000, "price": 590, "transit_days": 0}]}]`. A service with drawn tables has no postal ones. Extra fields on a location (such as `lat`, `lng`) are ignored.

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

**Drawn areas (Phase 7).** `golden/geo/` has its own `dataset.json` and `cases.json`, in the same format. Cases may carry `"point": {"lat": ..., "lng": ...}` (in `query` for listing cases) and `"area_events": [{"area", "lat", "lng"}]`, applied to the dataset before that case only. The error list adds `invalid_point`.

## Parquet (generated datasets)

One directory per dataset, as written by `promise_gen generate`:

| File | Columns |
|---|---|
| `manifest.json` | `format` (2), `country`, `scale`, `seed`, `year`, `events_start`, `sources`, `counts`, `files` (SHA-256 per file) |
| `areas.parquet` | `id`, `parent`, `time_zone` (null = inherited) |
| `area_ranges.parquet` | `area`, `key_start`, `key_end` |
| `holidays.parquet` | `date`, `area` |
| `locations.parquet` | `id`, `kind`, `area`, `working_weekdays` (list of `mon`..`sun`), `cutoff` (`HH:MM`), `handling_days`, `priority` |
| `services.parquet` | `id`, `carrier`, `method`, `working_weekdays`, `cubic_divisor`, `currency` |
| `restricted.parquet` | `service`, `key_start`, `key_end` |
| `rate_rows.parquet` | `service`, `origin`, `key_start`, `key_end`, `weight_min`, `weight_max`, `price`, `transit_days` |
| `skus.parquet` | `id`, `product`, `weight`, `length`, `width`, `height`, `category`, `relevance` (int64, unique, higher first) |
| `categories.parquet` | `id`, `skus` (how many), `traffic_weight` (sums to 1), largest first |
| `stock.parquet` | `sku`, `location`, `available` (sorted by SKU, then location) |
| `stock_events.parquet` | `ts` (UTC, ms), `sku`, `location`, `available` (new absolute value), in time order |
| `delivery_history.parquet` | `service`, `origin`, `dest_area`, `dest_key`, `dispatch_date`, `promised_days`, `promised_date`, `actual_date`, `actual_days` (working days of transit, before a destination holiday moves the date), `period` (`train` or `holdout`) |
| `history_truth.parquet` | `service`, `origin`, `dest_state`, `bias_days`, `late_probability`. Debugging only: estimators must not read it |
| `search_queries.parquet` | `id` (`q-00000000`..), `kind` (`clustered` or `scattered`), `skus` (how many it matches), `traffic_weight` (sums to 1) |
| `search_terms.parquet` | `query` (int32, the number in the query id), `sku` (int32, the row in `skus.parquet`, so `sku-` plus the number), sorted by query then SKU |
| `geo_locations.parquet` | dark stores (#45): the columns of `locations.parquet`, plus `lat`, `lng` (int64, millionths of a degree) |
| `geo_services.parquet` | drawn services: the columns of `services.parquet` |
| `geo_areas.parquet` | `id` (`ga-000000`..), `lat`, `lng` (lists of int64): one simple polygon per area, the ring closing from the last vertex to the first |
| `geo_rate_rows.parquet` | `service`, `origin`, `area`, `weight_min`, `weight_max`, `price`, `transit_days`. Rows of one table may overlap (geo protocol, section 3) |
| `geo_stock.parquet` | `sku`, `location`, `available` for the dark stores (sorted by SKU, then location) |
| `geo_stock_events.parquet` | as `stock_events.parquet`, for the dark stores |
| `geo_area_events.parquet` | `ts` (UTC, ms), `area`, `lat`, `lng`: the area's new polygon from `ts` on, in time order |
| `geo_points.parquet` | `postal_code` (8 digits), `lat`, `lng`, `municipality`: the pool queries draw their buyer from |

Unlike JSON, postal ranges here are **already encoded as keys** (int64), so readers don't need the country adapter for ranges; they still need it to encode the postal code in a query. `product` is extra information (variants of one product); the spec doesn't use it. `category`, `relevance` and `categories.parquet` (format 2) exist for the benchmark: a listing query names a category, and its candidate list is the category's SKUs by `relevance` descending ([candidate-interface.md](candidate-interface.md)). The two `search_*` files (#37, added without a format change: older readers ignore them) define the result sets of the shop's search stand-in in Phase 6 ([search-protocol.md](search-protocol.md)). Their SKUs are integer row numbers because at L there are about 10⁸ pairs. The `geo_*` files (#45, also without a format change) add the drawn delivery areas of Phase 7 ([geo-protocol.md](geo-protocol.md)); `python -m promise_gen geo <scale> --seed <n>` adds them to an existing dataset and leaves every other file as it was. `python -m promise_gen queries <scale> --seed <n>` adds them to a dataset generated before them, byte for byte the same as a fresh generation.

The reference reads this with `promise_ref.parquet.load_parquet`. That builds Python objects for everything: fine for S and M, too much for L, which candidates read directly.
