# t60-lab — Getting Started

On-demand quickstart and verification commands.

## Environment Setup
```powershell
uv sync --dev
```

## Core Verification
```powershell
uv run pytest -q
uv run ruff check .
```

## Harness & Living Code Wiki (`harness-builder` v2.1.0)
```powershell
uv run hb check --strict .
uv run hb wiki --check .
uv run hb doctor .
uv run hb arch-check .
uv run hb visualize .
```

## Move #2 CLI Quick Commands
```powershell
# Offline mock snapshot record
uv run python -m t60_lab.cli record --mode mock --data-dir data

# A/B replay with mock outcomes
uv run python -m t60_lab.cli ab-test --config config/experiments/move2_default.toml --silver-dir data/silver --use-mock-outcomes

# A/B replay settled against free Football-Data.co.uk match scores
uv run python -m t60_lab.cli ab-test --config config/experiments/move2_live_7d.toml --silver-dir data/silver --settle-football-data

# Inspect manifests, Bronze/Silver inventory, and live quota
uv run python -m t60_lab.cli status --data-dir data
uv run python -m t60_lab.cli probe --data-dir data
```

- **Format:** `_None configured_`
