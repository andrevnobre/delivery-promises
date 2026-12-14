# Synthetic data generator

Builds the Phase 1 datasets from public sources plus a seed. See [docs/data-card.md](../docs/data-card.md) for what is real and what is invented.

```bash
uv run pytest -q                           # unit tests (no network)
uv run python scripts/geography_report.py  # downloads sources into data/raw, prints a summary
```

The test on real data runs once `data/raw` has the sources, or with `DP_DOWNLOAD=1`.

| Module | Issue |
|---|---|
| `sources.py` | public sources, pinned and downloaded on demand |
| `geography.py` | #7: area tree, CEP ranges sized by population |
| `holidays.py` | #8: national, state and municipal holidays |
