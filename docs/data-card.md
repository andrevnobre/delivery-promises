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
