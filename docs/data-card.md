# Data card

What the synthetic data generator produces, what is real and what is invented. Generated data is never committed: it is rebuilt from a seed. Source data is downloaded at generation time into `data/raw/` (ignored by git).

Sections are added as each part of Phase 1 lands. Numbers below are for seed 42 and year 2027 (`uv run python generator/scripts/geography_report.py`).

## Sources

| Data | Source | Licence | Pinned by |
|---|---|---|---|
| Municipalities: IBGE code, name, state, coordinates, capital flag, time zone | [kelvins/municipios-brasileiros](https://github.com/kelvins/municipios-brasileiros) | MIT | commit `503e2f7` and SHA-256 of the file |
| Population | IBGE, Censo Demográfico 2022, SIDRA table 4709, variable 93 | Public, source must be cited ("IBGE") | sanity check on the number of municipalities |
| State CEP blocks | public first-level CEP ranges per state, as coded in [geobr](https://github.com/ipeaGIT/geobr)'s `cep_to_state` (IPEA) | MIT | copied into `generator/src/promise_gen/sources.py` |

## Geography (#7)

**Real:** the 5,571 municipalities, their states, coordinates and population, the CEP block of each state (27 states; AM, DF and GO have two blocks each).

**Invented:** where each municipality's CEPs fall inside its state block, and how many.

How the CEPs are handed out:

- In units of 1,000 keys (one 5-digit prefix), as real municipality ranges end in `-000` and `-999`.
- Proportional to population, with at least one unit per municipality (largest remainder method). One municipality, Boa Esperança do Norte (MT), was created after the 2022 census and gets the smallest population of its state.
- 3% of each state's units stay unassigned, scattered: postal codes there are errors (`unknown_postal_code`), like unused real prefixes.
- Order: the capital first, then a nearest-neighbour walk over coordinates, so nearby towns get nearby CEPs and prefix-based carrier grids follow geography.
- Cities above 1 million people get a second range further along the state block (São Paulo, Rio de Janeiro and others). A range that crosses the gap between two blocks of a state is split.

| | |
|---|---|
| Municipalities | 5,571 |
| Keys assigned | 95,933,000, in 5,589 ranges |
| Ranges per municipality | 1: 5,556 · 2: 12 · 3: 3 |
| Smallest / largest | 1,000 keys / 4,587,000 (São Paulo) |
| Largest five | São Paulo 4.59 M, Brasília 3.40 M, Rio de Janeiro 3.34 M, Salvador 1.42 M, Curitiba 1.14 M |

"Keys" are postal keys covered by a range, not real addressable CEPs: real Brazil has far fewer CEPs in use than the key space suggests. This only matters for how a random postal code is drawn in benchmarks (Phase 2), which should weight by population, not by keys.

**Time zones.** Each state has a default zone; a municipality overrides it only when the source gives a different UTC offset. That gives Fernando de Noronha (UTC−2) and the far west of Amazonas (UTC−5). Zone names in the source are coarse (`America/Porto_Velho` for all of UTC−4), so only offsets are used from it.

## Holidays (#8)

| Level | Real or invented | Count (2027) |
|---|---|---:|
| National | **Real**: 9 fixed dates (1 Jan, 21 Apr, 1 May, 7 Sep, 12 Oct, 2 Nov, 15 Nov, 20 Nov, 25 Dec) and Good Friday | 10 |
| State | **Invented**: one date per state, not on a national holiday | 27 |
| Municipal | **Invented**, see below | 15,707 |

Municipal holidays, per municipality:

- an anniversary on any day of the year;
- 70%: a patron saint's day from 13 common feast days (São Sebastião, São José, Santo Antônio, São João, São Pedro, Nossa Senhora da Conceição...);
- Carnival Monday and Tuesday: 80% of cities with 100k+ people or capitals, 40% of the rest;
- Corpus Christi: 70% of large cities, 30% of the rest.

Carnival and Corpus Christi are not national holidays in Brazil but are commonly declared locally, which is why they sit at this level.

**Area classes.** 5,429 of 5,571 municipalities have a unique (time zone, holiday set). As the toy measurement in [zones.md](zones.md) predicted, full zones will be close to one per municipality.

## Fulfilment network (#9)

All invented, placed on real municipalities.

| Scale | DCs | Stores | Sellers | Total |
|---|---:|---:|---:|---:|
| S | 3 | 1 | 1 | 5 |
| M | 8 | 30 | 12 | 50 |
| L | 20 | 300 | 180 | 500 |

- **DCs**: the most populous municipalities, skipping any within 300 km of a DC already placed. Monday to Friday (30% also Saturday), cutoff 14:00–17:00, handling 0 (30%) or 1 day, priority 1.
- **Stores**: municipalities with 100k+ people, drawn by population; a big city can have several. Monday to Saturday, cutoff 11:00–16:00, handling 0 (60%) or 1, priority 2.
- **Sellers**: any municipality, drawn by population^0.7. Monday to Friday, cutoff 12:00–15:00, handling 1–3 days, priority 3.

## Carriers and rate tables (#10)

All invented. Eight services that slice the country differently:

| Service | Method | Destinations sliced by | Picks up from | Weight bands (kg) | Cubic divisor |
|---|---|---|---|---|---:|
| economy | standard | 3-digit CEP prefix, all states | every location | 0.3 · 1 · 2 · 5 · 10 · 30 | 6000 |
| post | standard | municipality, all states (Mon–Sat) | DCs, stores | 0.5 · 1 · 2 · 5 · 10 · 30 | 6000 |
| express | express | capital vs rest of state | DCs | 1 · 5 · 10 · 30 | 5000 |
| south | standard | municipality, PR/SC/RS only | locations in the South and SP | 1 · 5 · 15 | 6000 |
| northeast | standard | 3-digit prefix, Northeast only | locations in the Northeast and SP | 1 · 5 · 15 | 6000 |
| heavy | standard | state | DCs | 10 · 30 · 50 · 100 | 3333 |
| sameday | same day | municipalities within 40 km (Mon–Sat) | DCs and stores with handling 0, in cities of 500k+ | 5 | 6000 |
| nextday | express | municipalities within 300 km, always 1 day | DCs, stores | 2 · 10 | 6000 |

- **Transit days**: from the distance between the origin and the **farthest** municipality in the range (carriers quote conservatively): base days + distance ÷ km per day, +1 or +2 days if the range touches the North, and +1 on 15% of routes as noise. Same-day and next-day are fixed at 0 and 1.
- **Prices**: grow with weight band and distance, rounded to 10 cents.
- **Restricted ranges**: economy doesn't serve the interior of AM, RR, AP and AC. Post has "risk areas": 2% of the 1,000-key units of each city above 1 million people.

| | S | M |
|---|---:|---:|
| Rate tables | 24 | 190 |
| Rows | 172,612 | 1,680,703 |
| Build and validation time (with geography) | 0.7 s | 2.8 s |
| Full zones | 6,466 | 6,663 |
| Carrier-only zones | 6,396 | 6,663 |
| Population reached by standard (min across origins) | 99% | 99% |
| Population reached by same day (max across origins) | 10% | 10% |

Scale L would have about ten times M's rows, which doesn't fit in Python objects. It will be generated straight to Parquet (#13).

**What this says about zones.** With a carrier priced per municipality and risk areas inside the large cities, carrier-only zones don't help: at M they equal full zones. On real-like data, plan for about one zone per municipality, plus the extra splits of the large cities.

## Catalog, stock and stock events (#11)

All invented.

**Catalog.** Products with 1 to 10 variants (mean 2.0); variants share weight and dimensions. Weight is log-normal around 600 g (p90 2.8 kg, p99 9.8 kg, clipped to 20 g–80 kg). Volume comes from weight and a log-normal density, so in 36% of SKUs the cubic weight (divisor 6000) is higher than the real weight. Popularity is Zipf-like (1/rank^0.9) over a random order. 80% of products are first-party, 20% belong to one marketplace seller each (sellers drawn Zipf-like).

**Stock.**

- First-party SKUs sit in k DCs, k = 1 + Binomial(DCs − 1, 0.02 + 0.3 × popularity percentile³): the long tail in one or two DCs, the most popular in many.
- Each store carries a popularity-weighted sample of first-party SKUs (2,000 at S, 20,000 at M and L), 1–10 units each.
- Marketplace SKUs sit only at their seller.
- 5% of SKUs have no stock anywhere; 1% of stock rows are explicit zeros.

**Stock events.** Changes to existing stock rows over one hour starting Monday 2027-03-08 10:00 in São Paulo, popular SKUs more often: sell-outs (to 0, 30%), sales (down 1–3 units) and restocks (from 0 back to 5–50). Each event carries the new absolute value; replaying them in order is consistent with the initial stock.

| | S | M | L |
|---|---:|---:|---:|
| SKUs | 10,000 | 1,000,000 | 10,000,000 |
| Products | 5,020 | 500,739 | 5,005,016 |
| SKUs with stock | 9,445 | 943,659 | 9,456,399 |
| Stock rows (DC / store / seller) | 12,989 (9,085 / 2,000 / 1,904) | 2,055,305 (1.27 M / 600 k / 190 k) | 29,218,188 (21.3 M / 6.0 M / 1.9 M) |
| Stock events | 10,000 | 100,000 | 1,000,000 |

## Output and validation (#13)

`uv run python -m promise_gen generate S|M|L` writes Parquet to `data/generated/<scale>-<seed>/` with a `manifest.json` (counts, source pins, SHA-256 of every file). Same seed, same bytes: checked by generating twice. Format: [dataset-format.md](dataset-format.md).

| | S | M | L |
|---|---:|---:|---:|
| Locations | 5 | 50 | 500 |
| Rate tables | 24 | 190 | 1,661 |
| Rate rows | 172,612 | 1,680,703 | 14,704,309 |
| Files on disk | 1 MB | 17 MB | 185 MB |
| Generation time | 0.7 s | 3.6 s | 35.5 s |
| Peak memory while generating | 0.1 GB | 0.7 GB | 5.5 GB |

`uv run python -m promise_gen validate S|M|L`:

- **S and M** load into the reference `Dataset` (which runs every check of the loader), check events against stock, and run the oracle on 2,000 random (SKU with stock, postal code drawn **by population**, time within the event week).

  | | S | M |
  |---|---:|---:|
  | Load time | 0.3 s | 4.2 s |
  | Oracle, per promise | 4 ms | 7 ms |
  | Deliverable pairs | 99.8% | 99.5% |
  | Pairs with standard / express / same day | 99.8% / 79.7% / 3.1% | 99.5% / 80.1% / 2.1% |

  About 15% of pairs land in tier 10 ("10 or more days"), mostly marketplace SKUs from a single seller to the other side of the country.

- **L** doesn't fit in Python objects, so it gets structural checks in Arrow and numpy: every event refers to an existing stock row, events are in time order, and rate rows never overlap within a table (neighbour check). No problems found.

## Delivery history (#12)

All invented, on the routes of the dataset. For the statistical promise (Phase 4).

Each shipment has an origin (DCs weighted 10, stores 2, sellers 1), a destination drawn **by population** with a key inside that municipality, and one of the services whose rate table from that origin covers the key (chosen at random). The dispatch day is a working day of the service between 1 January and 31 May 2027.

    actual transit = promised transit + route bias + remote extra + noise + late tail

| Part | Drawn | Values |
|---|---|---|
| Route bias | once per (service, origin, destination state) | −1 (15%), 0 (65%), +1 (15%), +2 (5%); same-day services 0 (90%) or +1 (10%) |
| Remote extra | once per municipality | +1 for 30% of towns under 50k people in the North |
| Noise | per shipment | −1 (10%), 0 (82%), +1 (8%) |
| Late tail | per shipment, probability drawn per route (2–15%) | 1 + Geometric(0.5) days |

Transit never goes below 0 for same-day services and below 1 for the others. Dates follow the spec: transit counts the service's working days, and a delivery on a holiday at the destination moves to the next working day. Promised dates were recomputed with the reference calendar and rate tables on 2,000 shipments per scale: all agree.

| | S | M | L |
|---|---:|---:|---:|
| Shipments | 99,950 | 998,887 | 4,986,895 |
| Training (Jan–Apr) / held out (May) | 80% / 20% | 80% / 20% | 80% / 20% |
| Routes by (service, origin, municipality) | 32,498 | 268,990 | 1,731,983 |
| … with fewer than 10 shipments | 95% | 94% | 96% |
| Routes by (service, origin, state), where bias lives | 440 | 3,149 | 26,893 |
| Mean days late (actual − promised) | 0.27 | 0.27 | 0.27 |
| Held-out shipments on time or early | 70% | 71% | 70% |
| Late by 3 or more days | 3.0% | 3.1% | 3.1% |

Most (service, origin, municipality) routes are sparse **on purpose**: an estimator has to borrow strength from coarser groups (state, service), which is the interesting part of Phase 4. Bias is drawn per state, so that coarser group is where the signal is; an estimator isn't told that.

`history_truth.parquet` holds the true bias and late probability of each (service, origin, state) route. It's for debugging and for checking estimators afterwards; an estimator must never read it.

Generation time with history: S 1.0 s, M 6.1 s, L 50.6 s (peak memory 5.7 GB).

## Categories and relevance (#14)

All invented. For the benchmark (protocol, section 3): a listing query names one category instead of a full-text search.

- **Categories.** Every SKU is in one leaf category, and the variants of a product share it. Target sizes are Zipf-like, size(r) = largest × r^−a, with `a` solved so the sizes add up to the catalog: at L, 200,000 SKUs down to 100 (a ≈ 0.74). M and S keep the same shape with sizes scaled by catalog size (M: 20,000 down to 10). Shuffled products are laid end to end over the target sizes, so a category can end up one product (up to 10 SKUs) off its target; that's why the smallest at L hold 92 or 93 SKUs, not 100, and the largest can hold a couple more than 200,000. Ids follow size: `c-00000000` is the largest.
- **Relevance.** Popularity times log-normal noise (σ 0.5), stored as an integer rank over the catalog: unique, higher first, so every candidate orders a category the same way with no float or tie-break questions. The head stays on top (the 1,000 most popular SKUs have a median rank in the top 0.3%); in the tail, where popularities are nearly equal, the noise reshuffles freely.
- **Traffic.** A weight per category for the workload generator (#16): Zipf over size rank, 1 / rank, so larger categories are browsed more often.

| | S | M | L |
|---|---:|---:|---:|
| Categories | 2,590 | 27,303 | 27,303 |
| SKUs per category: min / median / p90 / p99 / max | 1 / 3 / 7 / 26 / 200 | 2 / 17 / 56 / 305 / 20,001 | 92 / 168 / 554 / 3,068 / 200,000 |
| SKUs in the category of an average query (weighted by traffic) | 52 | 3,654 | 36,542 |
| Traffic to the 100 largest categories | 62% | 48% | 48% |

Seed 7 (tuning) gives the same shape: 27,303 categories at M and L, the smallest at L with 93 SKUs. At S many tiny targets end up empty, so seed 7 has 2,564 categories.

The last row of the table is what a listing costs: a query at L has to work out the delivery promise of about 36 thousand SKUs on average to fill `total` and `tier_counts`, and 200 thousand for the largest category. Paging only shortens the output, not the work.

Generating categories takes 2.7 s at L. Written as `category` and `relevance` in `skus.parquet` and as `categories.parquet` (format 2, [dataset-format.md](dataset-format.md)); `validate` checks them at every scale.

## Search queries (#37)

All invented. For Phase 6 ([search-protocol.md](search-protocol.md), section 4): the shop's search is a stand-in with no text, and a query is one token (`q-00000123`) whose result set is fixed here.

- **Sizes.** 2,000 queries per dataset, sizes log-uniform from 10 SKUs to 10% of the catalog (1,000 at S, 100,000 at M, 1,000,000 at L).
- **Clustered (half).** Categories drawn by their traffic weight, without replacement, until they hold enough SKUs. All of them are taken whole except the last, which gives a uniform random subset to reach the size exactly. Large categories carry most traffic, so a small clustered query is usually part of one big category.
- **Scattered (half).** SKUs drawn across the whole catalog by popularity, without replacement. The most popular SKUs land in almost every scattered query.
- **Traffic.** Zipf (1 / rank) over a random order of queries, independent of size, so broad and narrow queries are both common.

| | S | M | L |
|---|---:|---:|---:|
| (query, SKU) pairs | 449,616 | 23,214,995 | 186,491,465 |
| SKUs per query: min / median / p90 / max | 10 / 104 / 646 / 999 | 10 / 1,093 / 41,690 / 99,791 | 10 / 3,536 / 335,006 / 997,393 |
| SKUs per query, weighted by traffic | 186 | 8,934 | 71,069 |
| Tokens per SKU: mean / p99 / max | 45.0 / 350 / 918 | 23.2 / 187 / 934 | 18.6 / 153 / 914 |
| SKUs that no query matches | 0% | 0.7% | 1.5% |
| Categories in a clustered query: median / p90 | 4 / 20 | 2 / 19 | 1 / 16 |
| Size on disk (zstd) | 2.4 MB | 115 MB | 804 MB |

Seed 7 (tuning) has the same shape: 168,275,595 pairs at L, 63,582 SKUs per query weighted by traffic. The weighted mean at L is about twice the category listing of the main benchmark (36,542): a search here costs more promise work than a category page.

Generating the queries takes 2.1 s at S, 12 s at M and 2 to 3 minutes at L (3.2 GB peak). Written as `search_queries.parquet` and `search_terms.parquet` ([dataset-format.md](dataset-format.md)); `validate` checks them at every scale.

## Drawn areas (#45)

All invented. For Phase 7 ([geo-protocol.md](geo-protocol.md), section 4): quick-commerce dark stores that draw their delivery areas on the map. Code: `generator/src/promise_gen/geo.py`; added as `geo_*` files, so every earlier file stays byte for byte the same.

- **Urban radius** of a municipality: √(population ÷ (π × 3,000 people per km²)), clipped to 2–30 km. São Paulo gets 30 km, a city of 500k about 7 km.
- **Dark stores** in the 41 municipalities of 500k+ people (29% of the population), drawn by population: at L, São Paulo has 204 and Rio 97. Each sits at a uniform point within 0.6 × its city's urban radius. Open every day, cutoff 22:00, handling 0, priority 0.
- **Service `quick`**: same day, transit 0, every day, up to 10 kg. Each store draws two rings around itself: inner 1.5–3 km (R$ 4.90–8.90) and outer 3–8 km, at least 1 km wider (R$ 3–7 more). Both cover the inner ring, so the overlap rule (cheapest wins) is exercised at every store.
- **Shapes.** A circle is a regular 64-gon. 30% of outer rings are hand-drawn-like instead: 12–40 vertices at sorted random angles, 60–120% of the radius, at least 0.02 rad apart, so star-shaped around the store and simple. Coordinates are rounded to millionths of a degree.
- **Stock.** Each store carries a popularity-weighted sample of first-party SKUs among the 10 × assortment most popular, 1–30 units. Stock events over the same hour as the main stream, by popularity, with the same rules (sell-outs, sales, restocks).
- **Area events.** Every store shrinks its outer ring once in the hour (vertices pulled towards the store to 50–80%) and restores it 5–20 minutes later.
- **Buyer points.** A pool per dataset: municipality by population, postal key uniform in its ranges, point uniform in its urban disk, so point and postal code always agree.

| Seed 42 | S | M | L |
|---|---:|---:|---:|
| Dark stores; SKUs each | 20; 500 | 200; 3,000 | 1,000; 10,000 |
| Areas; vertices | 40; 2,338 | 400; 23,451 | 2,000; 117,682 |
| Stock rows; stock events; area events | 10,000; 2,000; 40 | 600,000; 20,000; 400 | 10,000,000; 100,000; 2,000 |
| Buyer points in the pool | 20,000 | 100,000 | 100,000 |
| Buyer points under at least one area | 4% | 18% | 27% |
| Distinct sets of areas over the map (res-9 cell centres) | 60 | 2,845 | 28,456 |
| Size on disk (zstd) | 0.5 MB | 3.4 MB | 23 MB |

H3 cells, counted with h3-py 4.5 (`generator/scripts/geo_report.py`; H3 isn't part of the semantics). "Per area" is the mean of cells touching one area; "boundary" is the share of those that an edge crosses, so an exact test is needed there:

| Resolution (cell area) | M: cells touching any area | M: per area | L: cells touching any area | L: per area | Boundary share |
|---|---:|---:|---:|---:|---:|
| 7 (5.2 km²) | 2,080 | 18 | 3,573 | 18 | 72% |
| 8 (0.74 km²) | 12,302 | 92 | 21,836 | 91 | 38% |
| 9 (0.11 km²) | 80,397 | 562 | 144,813 | 555 | 17% |
| 10 (0.015 km²) | 547,628 | 3,720 | 992,247 | 3,678 | 7% |

Seed 7 has the same shape (2,334 distinct area sets at M, 28,829 at L).

**What this says.** The map is small: under a million cells even at resolution 10, a few MB as a hash map. The hard part is overlap, not area: at L, São Paulo's 204 stores stack up to 46 areas over one place (median 5 where there is any, p99 33), and there are about 28 thousand distinct sets of areas. A zone keyed by "postal zone × set of areas" multiplies, so a candidate shouldn't precompute per combination. Generating takes 1 s at S, 2.5 s at M and 9 s at L.
