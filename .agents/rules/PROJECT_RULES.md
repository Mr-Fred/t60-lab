---
trigger: always_on
---
# t60-lab Project Rules

- **Safety boundary:** Research, probability calibration, snapshot recording, and immutable paper-trade shadow ledgers only — zero live sportsbook wagering or bet-execution code.
- **Point-in-time integrity:** Enforce `available_from_utc <= decision_as_of_utc`; sort ticks `created_at_utc ASC` and resolve the latest tick per book/outcome before dropping suspended/inactive quotes or `clone_of` white-labels.
- **Storage & Drive sync safety:** Keep the zero-`pyarrow` DuckDB/Polars Parquet bridge; write Silver Parquet and JSON manifests atomically via same-directory temp files + `os.replace`.
- **Secrets & notebook parity:** Redact API keys (`apiKey`, `x-apisports-key`) from logs/errors and never commit `.env` or `data/`; keep inline fallbacks in `notebooks/phase0_kill_test.ipynb` synced with `quant.py`, `datasets.py`, and `kill_test.py`.
- **Verification & governance:** Run `uv run pytest -q` and `uv run ruff check .`; keep commits atomic (`<= 400` lines) with paired tests; never delete or bypass `AGENTS.md`, `.agents/harness.json`, or this file.
