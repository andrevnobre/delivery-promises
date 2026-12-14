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
