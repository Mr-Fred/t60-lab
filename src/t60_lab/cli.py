"""Command-line interface for Move #2 modular snapshot recording and A/B shadow testing.

Strict safety boundary: research, snapshot recording, modeling, A/B shadow testing,
and immutable paper-trading ledger ONLY. Zero live sportsbook wagering execution.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from t60_lab.contracts import PRIORITY_LEAGUES, FixtureRecord, LineupSnapshotRecord, OddsTickRecord
from t60_lab.experiments import load_experiment_config, run_ab_experiment
from t60_lab.providers.mock import MOCK_DEFAULT_DECISION_UTC, MockOddsProvider
from t60_lab.providers.oddspapi import (
    DEFAULT_BOOKMAKER_SLUGS,
    OddsPapiHistoricalProvider,
    OddsPapiLiveProvider,
    _OddsPapiSession,
    redact_api_key,
)
from t60_lab.registry import LINEUP_REGISTRY, ensure_builtins_registered
from t60_lab.settlement import load_football_data_outcomes
from t60_lab.storage import (
    PollManifest,
    QuotaExceededError,
    archive_bronze_payload,
    format_utc_iso,
    read_json,
    utc_now,
    write_json_atomic,
    write_parquet_atomic,
    write_silver_fixtures,
    write_silver_lineups,
    write_silver_odds_ticks,
)


def _load_dotenv_if_present(env_path: Path = Path(".env")) -> None:
    """Minimal stdlib .env loader (does not overwrite existing env vars)."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        k = key.strip()
        v = val.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def _parse_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _default_data_dir() -> Path:
    env_dir = os.environ.get("T60_DATA_DIR", "").strip()
    return Path(env_dir) if env_dir else Path("data")


def _cmd_probe(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    session = _OddsPapiSession(
        data_dir=data_dir,
        quota_stop_pct=args.quota_stop_pct,
    )
    quota = session.check_quota()
    bookmakers = session.load_bookmakers(refresh=args.refresh)
    tournaments = session.load_tournaments(refresh=args.refresh)
    markets = session.load_markets(refresh=args.refresh)

    non_clones = [s for s, meta in bookmakers.items() if meta.clone_of is None]
    b1_tid = session.resolve_tournament_id("B1")

    sample_ticks = 0
    if args.fixture_id:
        hist = OddsPapiHistoricalProvider(session=session)
        ticks = hist.fetch_odds(
            args.fixture_id,
            bookmakers=list(DEFAULT_BOOKMAKER_SLUGS[:3]),
            league_code=args.league_code or "",
        )
        sample_ticks = len(ticks)
        if ticks:
            write_silver_odds_ticks(data_dir / "silver", ticks)

    summary = {
        "quota": {
            "limit": quota.limit,
            "used": quota.used,
            "remaining": quota.remaining,
            "is_active": quota.is_active,
        },
        "bookmakers_total": len(bookmakers),
        "bookmakers_non_clones": len(non_clones),
        "tournaments_total": len(tournaments),
        "resolved_b1_tournament_id": b1_tid,
        "markets_total": len(markets),
        "sample_fixture_id": args.fixture_id,
        "sample_historical_ticks": sample_ticks,
        "data_dir": str(data_dir),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def _cmd_record(args: argparse.Namespace) -> int:
    ensure_builtins_registered()
    data_dir = Path(args.data_dir)
    silver_dir = data_dir / "silver"
    leagues = _parse_csv(args.leagues) or list(PRIORITY_LEAGUES)
    bookmakers = _parse_csv(args.bookmakers) or None
    mode = args.mode
    lineup_provider = LINEUP_REGISTRY.get(args.lineup_provider)

    fixtures: list[FixtureRecord] = []
    all_ticks: list[OddsTickRecord] = []
    all_lineups: list[LineupSnapshotRecord] = []
    total_ticks_count = 0
    ticks_flushed = False
    fixtures_flushed = False
    partition_date = (
        format_utc_iso(args.decision_as_of)[:10]
        if args.decision_as_of
        else utc_now().strftime("%Y-%m-%d")
    )
    canonical_only = not args.include_all_markets
    manifest = PollManifest.for_provider(data_dir, mode)

    if mode == "mock":
        provider = MockOddsProvider()
        fixtures = provider.fetch_fixtures(leagues=leagues)
        if args.max_fixtures is not None:
            fixtures = fixtures[: args.max_fixtures]
        for fx in fixtures:
            ticks = provider.fetch_odds(fx.fixture_id, bookmakers=bookmakers)
            all_ticks.extend(ticks)
            archive_bronze_payload(
                data_dir,
                "mock",
                "mock_historical_odds",
                {"fixture_id": fx.fixture_id, "n_ticks": len(ticks)},
            )
            manifest.record("mock", fx.fixture_id, "T-60m", "done", persist=False)
            lu = lineup_provider.fetch_lineup(
                fx.fixture_id,
                external_fixture_id=fx.external_providers.get("sofascoreId"),
                league_code=fx.league_code,
                window_key="T-40m",
            )
            if lu is not None:
                all_lineups.append(lu)
        manifest.save()
    else:
        session = _OddsPapiSession(
            data_dir=data_dir,
            quota_stop_pct=args.quota_stop_pct,
        )
        hist_provider = OddsPapiHistoricalProvider(session=session)
        live_provider = OddsPapiLiveProvider(session=session)

        if mode == "historical":
            fixtures = hist_provider.fetch_fixtures(
                leagues=leagues,
                status_id=2,
                lookback_days=args.historical_lookback_days,
            )
            if args.max_fixtures is not None:
                fixtures = fixtures[: args.max_fixtures]
            fx_path = write_silver_fixtures(silver_dir, fixtures, partition_date=partition_date)
            fixtures_flushed = True
            pending_ticks: list[OddsTickRecord] = []
            try:
                for idx, fx in enumerate(fixtures, start=1):
                    if manifest.should_skip(mode, fx.fixture_id, "settled"):
                        print(
                            f"[historical] {idx}/{len(fixtures)} {fx.league_code} "
                            f"{fx.fixture_id} (skipped: manifest)",
                            file=sys.stderr,
                            flush=True,
                        )
                        continue
                    ticks = hist_provider.fetch_odds(
                        fx.fixture_id,
                        bookmakers=bookmakers,
                        league_code=fx.league_code,
                        canonical_markets_only=canonical_only,
                    )
                    pending_ticks.extend(ticks)
                    total_ticks_count += len(ticks)
                    manifest.record(mode, fx.fixture_id, "settled", "settled", persist=False)
                    print(
                        f"[historical] {idx}/{len(fixtures)} {fx.league_code} "
                        f"{fx.fixture_id} (+{len(ticks)} ticks)",
                        file=sys.stderr,
                        flush=True,
                    )
                    if idx % 5 == 0 and pending_ticks:
                        write_silver_odds_ticks(
                            silver_dir, pending_ticks, partition_date=partition_date
                        )
                        pending_ticks.clear()
                        ticks_flushed = True
                        manifest.save()
            finally:
                if pending_ticks:
                    write_silver_odds_ticks(
                        silver_dir, pending_ticks, partition_date=partition_date
                    )
                    pending_ticks.clear()
                    ticks_flushed = True
                manifest.save()
        elif mode == "live":
            fixtures = live_provider.fetch_fixtures(leagues=leagues)
            if args.max_fixtures is not None:
                fixtures = fixtures[: args.max_fixtures]
            try:
                for fx in fixtures:
                    ticks = live_provider.fetch_odds(
                        fx.fixture_id,
                        bookmakers=bookmakers,
                        league_code=fx.league_code,
                    )
                    all_ticks.extend(ticks)
                    manifest.record(mode, fx.fixture_id, "live", "done", persist=False)
                    lu = lineup_provider.fetch_lineup(
                        fx.fixture_id,
                        external_fixture_id=fx.external_providers.get("sofascoreId"),
                        league_code=fx.league_code,
                        window_key="T-40m",
                    )
                    if lu is not None:
                        all_lineups.append(lu)
            finally:
                manifest.save()
        elif mode == "hybrid":
            # 7 req/mo discovery + 0-quota settled historical + optional 1-league live probe
            hist_fixtures = hist_provider.fetch_fixtures(
                leagues=leagues,
                status_id=2,
                lookback_days=args.historical_lookback_days,
            )
            if args.max_fixtures is not None:
                hist_fixtures = hist_fixtures[: args.max_fixtures]
            fixtures.extend(hist_fixtures)
            fx_path = write_silver_fixtures(silver_dir, fixtures, partition_date=partition_date)
            fixtures_flushed = True
            pending_ticks = []
            try:
                for idx, fx in enumerate(hist_fixtures, start=1):
                    if manifest.should_skip(mode, fx.fixture_id, "settled"):
                        continue
                    ticks = hist_provider.fetch_odds(
                        fx.fixture_id,
                        bookmakers=bookmakers,
                        league_code=fx.league_code,
                        canonical_markets_only=canonical_only,
                    )
                    pending_ticks.extend(ticks)
                    total_ticks_count += len(ticks)
                    manifest.record(mode, fx.fixture_id, "settled", "settled", persist=False)
                    print(
                        f"[hybrid] {idx}/{len(hist_fixtures)} {fx.league_code} "
                        f"{fx.fixture_id} (+{len(ticks)} ticks)",
                        file=sys.stderr,
                        flush=True,
                    )
                    if idx % 5 == 0 and pending_ticks:
                        write_silver_odds_ticks(
                            silver_dir, pending_ticks, partition_date=partition_date
                        )
                        pending_ticks.clear()
                        ticks_flushed = True
                        manifest.save()
                if args.live_league:
                    live_fixtures = live_provider.fetch_fixtures(leagues=[args.live_league])
                    if args.max_fixtures is not None:
                        live_fixtures = live_fixtures[: args.max_fixtures]
                    fixtures.extend(live_fixtures)
                    fx_path = write_silver_fixtures(
                        silver_dir, fixtures, partition_date=partition_date
                    )
                    for fx in live_fixtures:
                        live_ticks = live_provider.fetch_odds(
                            fx.fixture_id,
                            bookmakers=bookmakers,
                            league_code=fx.league_code,
                        )
                        pending_ticks.extend(live_ticks)
                        total_ticks_count += len(live_ticks)
                        manifest.record(mode, fx.fixture_id, "live_probe", "done", persist=False)
            finally:
                if pending_ticks:
                    write_silver_odds_ticks(
                        silver_dir, pending_ticks, partition_date=partition_date
                    )
                    pending_ticks.clear()
                    ticks_flushed = True
                manifest.save()
        else:
            raise ValueError(f"Unsupported record mode: {mode!r}")

    if not fixtures_flushed:
        fx_path = write_silver_fixtures(silver_dir, fixtures, partition_date=partition_date)
    if ticks_flushed:
        ticks_path = silver_dir / "odds_ticks" / f"{partition_date}.parquet"
        ticks_recorded = total_ticks_count
    else:
        ticks_path = write_silver_odds_ticks(silver_dir, all_ticks, partition_date=partition_date)
        ticks_recorded = len(all_ticks)
    lineups_path = (
        write_silver_lineups(silver_dir, all_lineups, partition_date=partition_date)
        if all_lineups
        else None
    )

    summary = {
        "mode": mode,
        "leagues": leagues,
        "fixtures_recorded": len(fixtures),
        "ticks_recorded": ticks_recorded,
        "lineups_recorded": len(all_lineups),
        "silver_fixtures_path": str(fx_path),
        "silver_ticks_path": str(ticks_path),
        "silver_lineups_path": str(lineups_path) if lineups_path else None,
        "manifest_path": str(manifest.path),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def _cmd_ab_test(args: argparse.Namespace) -> int:
    cfg = load_experiment_config(Path(args.config))
    silver_dir = Path(args.silver_dir)
    ledger_path = (
        Path(args.ledger_path)
        if args.ledger_path
        else silver_dir.parent / "experiments" / f"{cfg.experiment_id}_ledger.parquet"
    )
    cutoff = args.decision_as_of or cfg.decision_as_of_utc
    if (
        not cutoff
        and silver_dir.exists()
        and (silver_dir / "odds_ticks").exists()
        and all(v.provider == "mock" for v in cfg.variants)
    ):
        # Safe mock default only when every variant targets mock data.
        cutoff = MOCK_DEFAULT_DECISION_UTC

    settlement_audit: dict[str, Any] | None = None
    if args.use_mock_outcomes:
        outcomes: dict[str, Any] | None = MockOddsProvider.mock_outcomes()
    elif args.settle_football_data:
        provider_slugs = sorted(
            {v.provider for v in cfg.variants if v.provider and v.provider not in ("*", "all")}
        ) or None
        outcomes, settlement_audit = load_football_data_outcomes(
            silver_dir,
            cache_dir=silver_dir.parent / "reference",
            provider_slugs=provider_slugs,
            refresh=args.refresh_scores,
        )
    else:
        outcomes = None
    ledger_df, scorecard_df = run_ab_experiment(
        cfg,
        silver_dir,
        decision_as_of_utc=cutoff,
        outcomes=outcomes,
        ledger_path=ledger_path,
    )

    out_payload: dict[str, Any] = {
        "experiment_id": cfg.experiment_id,
        "config_hash": cfg.config_hash,
        "ledger_rows": ledger_df.height,
        "scorecard": scorecard_df.to_dicts(),
    }
    if settlement_audit is not None:
        out_payload["settlement"] = settlement_audit

    if args.out:
        out_path = Path(args.out)
        if out_path.suffix.lower() == ".parquet":
            write_parquet_atomic(scorecard_df, out_path)
        else:
            write_json_atomic(out_payload, out_path)

    stdout_payload = {
        "experiment_id": cfg.experiment_id,
        "config_hash": cfg.config_hash,
        "decision_as_of_utc": cutoff,
        "ledger_path": str(ledger_path),
        "ledger_rows": ledger_df.height,
        "scorecard": scorecard_df.to_dicts(),
    }
    if settlement_audit is not None:
        stdout_payload["settlement"] = settlement_audit
    print(json.dumps(stdout_payload, indent=2, sort_keys=True))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    manifests: dict[str, Any] = {}
    manifest_dir = data_dir / "manifest"
    if manifest_dir.exists():
        for mf_path in sorted(manifest_dir.glob("*_poll_manifest.json")):
            provider = mf_path.name.replace("_poll_manifest.json", "")
            mf = PollManifest(mf_path, provider=provider)
            manifests[provider] = mf.summary()

    def _count_files(subdir: Path, pattern: str) -> int:
        return len(list(subdir.rglob(pattern))) if subdir.exists() else 0

    account_path = data_dir / "reference" / "oddspapi_account.json"
    quota_snapshot = read_json(account_path) if account_path.exists() else None

    summary = {
        "data_dir": str(data_dir),
        "bronze_archives": _count_files(data_dir / "bronze", "*.jsonl.gz"),
        "silver_fixtures_partitions": _count_files(data_dir / "silver" / "fixtures", "*.parquet"),
        "silver_ticks_partitions": _count_files(data_dir / "silver" / "odds_ticks", "*.parquet"),
        "silver_lineups_partitions": _count_files(data_dir / "silver" / "lineups", "*.parquet"),
        "experiment_ledgers": _count_files(data_dir / "experiments", "*.parquet"),
        "manifests": manifests,
        "cached_quota": quota_snapshot,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="t60-lab",
        description="t60-lab Move #2 modular snapshot recorder and A/B shadow testing CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="<10 credit OddsPapi v4 bootstrap probe.")
    p_probe.add_argument("--data-dir", default=str(_default_data_dir()))
    p_probe.add_argument("--quota-stop-pct", type=float, default=0.85)
    p_probe.add_argument("--refresh", action="store_true")
    p_probe.add_argument(
        "--fixture-id",
        default=None,
        help="Optional settled fixture for 0-quota sample.",
    )
    p_probe.add_argument("--league-code", default=None)
    p_probe.set_defaults(func=_cmd_probe)

    p_rec = sub.add_parser("record", help="Record Bronze raw + Silver Parquet snapshots.")
    p_rec.add_argument(
        "--mode",
        choices=("mock", "historical", "live", "hybrid"),
        default="mock",
    )
    p_rec.add_argument("--data-dir", default=str(_default_data_dir()))
    p_rec.add_argument("--leagues", default=",".join(PRIORITY_LEAGUES))
    p_rec.add_argument("--bookmakers", default="")
    p_rec.add_argument("--quota-stop-pct", type=float, default=0.85)
    p_rec.add_argument("--decision-as-of", default=None)
    p_rec.add_argument("--max-fixtures", type=int, default=None)
    p_rec.add_argument("--historical-lookback-days", type=int, default=30)
    p_rec.add_argument(
        "--include-all-markets",
        action="store_true",
        help="Persist non-canonical market_* props/corners/halves into Silver.",
    )
    p_rec.add_argument("--lineup-provider", default="null")
    p_rec.add_argument("--live-league", default="B1")
    p_rec.set_defaults(func=_cmd_record)

    p_ab = sub.add_parser(
        "ab-test",
        help="Run declarative A/B shadow experiment over Silver Parquet.",
    )
    p_ab.add_argument("--config", required=True)
    p_ab.add_argument("--silver-dir", required=True)
    p_ab.add_argument("--ledger-path", default=None)
    p_ab.add_argument("--decision-as-of", default=None)
    p_ab.add_argument("--out", default=None)
    p_ab.add_argument("--use-mock-outcomes", action="store_true")
    p_ab.add_argument(
        "--settle-football-data",
        action="store_true",
        help="Fetch/cache free Football-Data.co.uk CSVs and settle shadow orders for realized ROI.",
    )
    p_ab.add_argument(
        "--refresh-scores",
        action="store_true",
        help="Force re-download of cached Football-Data.co.uk score CSVs.",
    )
    p_ab.set_defaults(func=_cmd_ab_test)

    p_stat = sub.add_parser(
        "status",
        help="Summarize manifests, Bronze/Silver partitions, and quota.",
    )
    p_stat.add_argument("--data-dir", default=str(_default_data_dir()))
    p_stat.set_defaults(func=_cmd_status)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _load_dotenv_if_present()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except QuotaExceededError as exc:
        print(f"ERROR [quota]: {redact_api_key(str(exc))}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: {redact_api_key(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
