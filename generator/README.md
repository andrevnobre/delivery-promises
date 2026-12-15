# Synthetic data generator

Builds the Phase 1 datasets from public sources plus a seed. See [docs/data-card.md](../docs/data-card.md) for what is real and what is invented.

```bash
uv run python -m promise_gen generate S   # or M, L; writes data/generated/S-42
uv run python -m promise_gen validate S   # loader checks + oracle on a sample (structural only for L)
uv run pytest -q                           # unit tests (no network)
uv run python scripts/geography_report.py  # downloads sources into data/raw, prints a summary
uv run python scripts/network_report.py S M # network, rate tables, zones and reach per scale
```

The test on real data runs once `data/raw` has the sources, or with `DP_DOWNLOAD=1`.

| Module | Issue |
|---|---|
| `sources.py` | public sources, pinned and downloaded on demand |
| `geography.py` | #7: area tree, CEP ranges sized by population |
| `holidays.py` | #8: national, state and municipal holidays |
| `network.py` | #9: DCs, stores, sellers per scale |
| `carriers.py` | #10: eight services, their grids and rate tables |
| `build.py` | assembles a `Dataset` for a scale |
| `catalog.py` | #11: SKUs, stock and stock events (numpy) |
| `write.py` | #13: Parquet output and manifest |
| `validate.py` | #13: validation |
| `history.py` | #12: delivery history and its ground truth |
