# t60-lab — Dependency Policy

On-demand dependency reference.

## Declared Dependencies (`pyproject.toml`)
- **Python:** `>=3.12`
- **Runtime:** `duckdb >= 2.0.1`, `httpx >= 0.29.0`, `matplotlib >= 3.11.2`, `polars >= 2.2.0` (plus stdlib `tomllib`, `gzip`, `hashlib`, `argparse`, `dataclasses`, `typing.Protocol`).
- **Dev (`[dependency-groups] dev`):** `harness-builder >= 2.1.0`, `pytest >= 9.2.0`, `ruff >= 0.17.7`.

## Policy
- **Encouraged:** Python 3.12 standard library and existing audited runtime libraries (`polars`, `duckdb`, `httpx`, `matplotlib`).
- **Discouraged:** Heavy validation, web, or ORM frameworks (`pydantic`, `fastapi`, `sqlalchemy`) in Move #1/#2 modules where frozen `slots=True` dataclasses and `tomllib` suffice.
- **Banned:**
  - `pyarrow` — preserve the zero-`pyarrow` DuckDB/Polars Parquet bridge across Windows and Colab.
  - Unmaintained or unsafe runtime dependencies.
  - Live sportsbook wagering/execution SDKs or browser-automation bet placement libraries.
