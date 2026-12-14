# Reference implementation

The oracle: slow, written to mirror [docs/domain.md](../docs/domain.md) step by step. Every faster candidate is checked against it.

```bash
uv run pytest -q
```

| Module | Spec section |
|---|---|
| `postal.py` | 1: postal keys, ranges, numeric and alphanumeric encodings |
| `areas.py` | 1: administrative area tree, time zone inheritance, postal key → leaf |
| `country.py` | 1: country adapter interface, raw postal code → (key, destination area) |
| `countries/brazil.py` | Brazil adapter: CEP, state > municipality, IBGE codes, state time zones |
| `model.py` | 3–5: locations, services |
| `calendar.py` | 2, 6, 7: holidays, business days, the five-step delivery date, tier |
