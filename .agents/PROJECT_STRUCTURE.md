# t60-lab — Project Structure

On-demand architecture and directory map (not loaded into `always_on` context).

## Safety Boundary
Quantitative research, point-in-time historical backtesting, odds/lineup snapshot recording, and immutable shadow/paper-trading ledger only — zero live sportsbook wagering or bet-execution code.

## Architecture Style
Modular deep vertical modules (`src/t60_lab/`) with explicit `Protocol` contracts, frozen `slots=True` dataclasses, and string-keyed registries.

## Move #1 — Phase 0 Kill-Test & Strategy Lab v2 (`src/t60_lab/`)
- `quant.py` — Overround, Multiplicative/Power/cancellation-safe Shin devigging, worst-case consensus `min(p_power, p_shin)`, Dixon-Coles score matrices, Elo 1X2, exact quarter/whole-line EV & fractional/Baker-McHale Kelly, 1X2/AH/O-U settlement math, Log-Loss & Brier scores.
- `datasets.py` — `Football-Data.co.uk` (10 European leagues × 5 seasons) & `Club Elo` loaders, `TEAM_ALIAS_MAP` entity resolution, point-in-time Elo computation, and zero-`pyarrow` DuckDB/Polars Parquet bridge.
- `models.py` — Point-in-time Dixon-Coles shots/goals probability model (`compute_pit_dc_shots_probs`).
- `kill_test.py` — Vig, line-movement, phantom-longshot, calibration, naive-favorite kill-test, and target-league ranking tables.
- `strategies.py` — Out-of-sample Strategy Lab v2 (`run_strategy_lab`), palpable-error typo guard (`<= 1.25 * pin_odds`), draw and odds-band diagnostics.
- `__init__.py` — Public Move #1 package exports (`__version__ = "0.1.0"`).

## Move #2 — Modular Snapshot Recorder, A/B Shadow Lab & Settlement (`src/t60_lab/`)
- `contracts.py` — `@runtime_checkable` `Protocol` interfaces (`OddsProvider`, `LineupProvider`, `EntityResolver`, `ProbabilityModel`, `StrategyPolicy`) and frozen `slots=True` domain dataclasses.
- `registry.py` — String-keyed `PROVIDER_REGISTRY`, `LINEUP_REGISTRY`, `MODEL_REGISTRY`, and `STRATEGY_REGISTRY`.
- `providers/` — Swappable external data adapters and resolvers:
  - `oddspapi.py` — `OddsPapi` v4 historical + live client (`apiKey` redaction, cooldowns, `ETag`/`304`, `cloneOf` metadata, and `0.85` `QuotaCircuitBreaker`).
  - `api_football.py` — `API-Football` v3 lineup provider.
  - `entity_resolver.py` — `HybridEntityResolver` (external provider IDs first, then cohort/alias normalization).
  - `mock.py` — Offline deterministic fixture/odds provider.
  - `null_lineup.py` — No-op `$0/mo` default lineup provider.
- `storage.py` — Atomic temp-file + `os.replace` writers (`write_parquet_atomic`, `write_parquet_immutable`, `write_json_atomic`), gzipped Bronze archiver (`archive_bronze_payload`), `PollManifest`, and bi-temporal `query_asof_odds` (`created_at_utc ASC` sort, `available_from_utc <= decision_as_of_utc`, latest-tick resolution before dropping suspended/inactive quotes or clones).
- `experiments.py` — Declarative TOML/JSON A/B runner (`run_ab_experiment`) producing idempotent SHA-256 `ShadowOrderRecord` ledgers and side-by-side variant scorecards.
- `settlement.py` — Free `Football-Data.co.uk` match-score loader and shadow-order settlement (`load_football_data_outcomes`).
- `cli.py` — `t60-lab` entrypoint (`probe`, `record`, `ab-test` including `--settle-football-data`, `status`).

## Supporting Directories
- `config/experiments/` — Declarative experiment configs (`move2_default.toml`, `move2_live_7d.toml`).
- `notebooks/` — `phase0_kill_test.ipynb` (standalone Colab fallback kept in sync with `src/t60_lab`).
- `scripts/windows/` — Task Scheduler & manual runner scripts (`register_tasks.ps1`, `run_recorder.ps1`).
- `data/` — Gitignored local/Google-Drive-synced data lake (`bronze/`, `silver/`, `manifest/`, `reference/`, `experiments/`, `logs/`).
- `tests/` — Pytest suites (`test_phase0_quant.py`, `test_notebook_integrity.py`, `test_move2_modular.py`, `test_move2_live_oddspapi.py`, `test_move2_settlement.py`).
- `docs/` — Living Code Wiki (`CODE_WIKI.md`), designs (`designs/`), plans (`plans/`), and ADRs (`adr/`).
