"""Hermetic offline tests for free Football-Data.co.uk match-score settlement."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import polars as pl
import pytest

from t60_lab.contracts import FixtureRecord, OddsTickRecord
from t60_lab.datasets import FOOTBALL_DATA_SCHEMA
from t60_lab.experiments import ExperimentConfig, VariantConfig, run_ab_experiment
from t60_lab.settlement import (
    load_football_data_outcomes,
    match_fixtures_to_fd_outcomes,
    season_code_for_date,
)
from t60_lab.storage import write_silver_fixtures, write_silver_odds_ticks


def test_season_code_for_date() -> None:
    assert season_code_for_date(dt.date(2026, 7, 1)) == "2627"
    assert season_code_for_date(dt.date(2026, 12, 20)) == "2627"
    assert season_code_for_date(dt.date(2027, 2, 10)) == "2627"
    assert season_code_for_date(dt.date(2027, 6, 30)) == "2627"


def test_match_fixtures_to_fd_outcomes_aliases_and_guards() -> None:
    pairs = [
        ("fx_d1_1", "D1", "2026-12-19T14:30:00Z", "FSV Mainz", "1. FC Cologne"),
        ("fx_d1_2", "D1", "2026-12-20T16:30:00Z", "Schalke 04", "Borussia Monchengladbach"),
        ("fx_b1_1", "B1", "2026-12-20T17:30:00Z", "Union Saint-Gilloise", "Club Brugge"),
        ("fx_p1_1", "P1", "2026-12-22T20:45:00Z", "Sporting CP", "Estoril Praia"),
        ("fx_sp1_1", "SP1", "2026-12-20T15:15:00Z", "RC Deportivo de A Coruna", "Real Madrid"),
        ("fx_sp1_2", "SP1", "2026-12-20T17:30:00Z", "RC Celta de Vigo", "Atletico Madrid"),
        ("fx_n1_1", "N1", "2026-12-19T19:00:00Z", "Fortuna Sittard", "Sparta Rotterdam"),
        # Wrong date (>1 day off) must NOT match
        ("fx_wrong_date", "D1", "2026-12-10T14:30:00Z", "FSV Mainz", "1. FC Cologne"),
        # Wrong league must NOT match
        ("fx_wrong_div", "I1", "2026-12-22T20:45:00Z", "Sporting CP", "Estoril Praia"),
    ]
    fx_rows = [
        {
            "fixture_id": fid,
            "provider_slug": "oddspapi_historical",
            "league_code": lg,
            "kickoff_utc": ko,
            "home_team": h,
            "away_team": a,
            "status_id": 2,
            "tournament_id": 1,
            "season": "2627",
            "external_providers_json": "{}",
            "ingested_at_utc": "2026-12-23T10:00:00Z",
        }
        for fid, lg, ko, h, a in pairs
    ]
    fx_df = pl.DataFrame(fx_rows)

    fd_rows = [
        ("D1", dt.date(2026, 12, 19), "Mainz", "FC Koln", 2, 2, "D"),
        ("D1", dt.date(2026, 12, 20), "Schalke 04", "M'gladbach", 2, 1, "H"),
        ("B1", dt.date(2026, 12, 20), "St. Gilloise", "Club Brugge", 2, 2, "D"),
        ("P1", dt.date(2026, 12, 22), "Sp Lisbon", "Estoril", 3, 1, "H"),
        ("SP1", dt.date(2026, 12, 20), "La Coruna", "Real Madrid", 0, 3, "A"),
        ("SP1", dt.date(2026, 12, 20), "Celta", "Ath Madrid", 0, 2, "A"),
        ("N1", dt.date(2026, 12, 19), "For Sittard", "Sparta Rotterdam", 1, 2, "A"),
    ]
    fd_base = {col: None for col in FOOTBALL_DATA_SCHEMA}
    fd_df = pl.DataFrame(
        [
            {
                **fd_base,
                "div": div,
                "match_date": d,
                "home_team": h,
                "away_team": a,
                "fthg": hg,
                "ftag": ag,
                "ftr": ftr,
            }
            for div, d, h, a, hg, ag, ftr in fd_rows
        ],
        schema=FOOTBALL_DATA_SCHEMA,
    )

    outcomes, audit = match_fixtures_to_fd_outcomes(fx_df, fd_df)
    assert audit["fixtures_total"] == 9
    assert audit["fixtures_matched"] == 7
    assert {u["fixture_id"] for u in audit["unmatched"]} == {"fx_wrong_date", "fx_wrong_div"}
    assert outcomes["fx_d1_1"]["fthg"] == 2 and outcomes["fx_d1_1"]["ftr"] == "D"
    assert outcomes["fx_sp1_1"]["ftag"] == 3 and outcomes["fx_sp1_1"]["ftr"] == "A"
    assert outcomes["fx_p1_1"]["fthg"] == 3 and outcomes["fx_p1_1"]["ftr"] == "H"


def test_load_fd_outcomes_settlement_and_ledger_backfill(tmp_path: Path) -> None:
    silver_dir = tmp_path / "silver"
    cache_dir = tmp_path / "reference"
    ledger_path = tmp_path / "experiments" / "settle_ledger.parquet"

    write_silver_fixtures(
        silver_dir,
        [
            FixtureRecord(
                fixture_id="fx_b1_win",
                provider_slug="oddspapi_historical",
                league_code="B1",
                kickoff_utc="2026-12-20T18:00:00Z",
                home_team="Union Saint-Gilloise",
                away_team="Club Brugge",
                status_id=2,
                tournament_id=38,
            )
        ],
        partition_date="2026-12-23",
    )

    def _tick(
        m_id: str,
        m_key: str,
        line: float | None,
        out_k: str,
        book: str,
        odds: float,
        created: str,
        avail: str,
    ) -> OddsTickRecord:
        return OddsTickRecord(
            provider_slug="oddspapi_historical",
            fixture_id="fx_b1_win",
            league_code="B1",
            market_id=m_id,
            market_key=m_key,
            line=line,
            outcome_key=out_k,
            bookmaker_slug=book,
            bookmaker_name=book,
            clone_of=None,
            bookmaker_is_active=True,
            decimal_odds=odds,
            created_at_utc=created,
            available_from_utc=avail,
            bookmaker_changed_at_utc=None,
            is_active=True,
            is_suspended=False,
            feed_delay_sec=30 if book == "pinnacle+30" else 0,
        )

    ticks: list[OddsTickRecord] = []
    # 1X2 (Home favorite wins 3-1 -> profit = +0.90)
    for out_k, pin_o, soft_o, pin_close in (
        ("H", 1.80, 1.90, 1.72),
        ("D", 3.60, 3.55, 3.70),
        ("A", 4.50, 4.40, 4.70),
    ):
        ticks.append(
            _tick(
                "101", "1x2", None, out_k, "pinnacle+30", pin_o,
                "2026-12-20T16:30:00Z", "2026-12-20T16:30:30Z",
            )
        )
        ticks.append(
            _tick(
                "101", "1x2", None, out_k, "bet365", soft_o,
                "2026-12-20T16:30:00Z", "2026-12-20T16:30:00Z",
            )
        )
        ticks.append(
            _tick(
                "101", "1x2", None, out_k, "pinnacle+30", pin_close,
                "2026-12-20T17:55:00Z", "2026-12-20T17:55:30Z",
            )
        )

    # AH -0.25 (3-1 win -> full win at 2.04 -> +1.04) and O/U 2.5 (4 goals -> Over wins)
    for m_id, m_key, line, outcomes_spec in (
        ("1070", "ah", -0.25, [("H", 1.90, 2.04, 1.82), ("A", 2.00, 1.92, 2.08)]),
        ("1010", "ou_2.5", 2.5, [("O", 1.85, 1.98, 1.78), ("U", 2.05, 1.95, 2.15)]),
    ):
        for out_k, pin_o, soft_o, pin_close in outcomes_spec:
            ticks.append(
                _tick(
                    m_id, m_key, line, out_k, "pinnacle+30", pin_o,
                    "2026-12-20T16:30:00Z", "2026-12-20T16:30:30Z",
                )
            )
            ticks.append(
                _tick(
                    m_id, m_key, line, out_k, "bet365", soft_o,
                    "2026-12-20T16:30:00Z", "2026-12-20T16:30:00Z",
                )
            )
            ticks.append(
                _tick(
                    m_id, m_key, line, out_k, "pinnacle+30", pin_close,
                    "2026-12-20T17:55:00Z", "2026-12-20T17:55:30Z",
                )
            )
    write_silver_odds_ticks(silver_dir, ticks, partition_date="2026-12-23")

    cfg = ExperimentConfig(
        experiment_id="fd_settle_test",
        decision_as_of_utc="T-60m",
        variants=(
            VariantConfig(
                variant_id="fav",
                provider="oddspapi_historical",
                strategy="b1a_fav_price_shop",
            ),
            VariantConfig(
                variant_id="ah",
                provider="oddspapi_historical",
                strategy="b1c_ah_price_shop",
            ),
            VariantConfig(
                variant_id="ou",
                provider="oddspapi_historical",
                strategy="b1d_ou25_price_shop",
            ),
        ),
    )

    # First run WITHOUT outcomes leaves rows SHADOW_PAPER with original git_sha
    ledger_unsettled, _ = run_ab_experiment(
        cfg, silver_dir, ledger_path=ledger_path, git_sha="origsha"
    )
    assert ledger_unsettled.height == 3
    assert set(ledger_unsettled["status"].to_list()) == {"SHADOW_PAPER"}
    assert all(p is None for p in ledger_unsettled["settled_profit"].to_list())

    # Second run WITH mocked Football-Data.co.uk CSV settles and preserves origsha
    csv_body = (
        "Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR\n"
        "B1,20/12/2026,18:00,St. Gilloise,Club Brugge,3,1,H\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/2627/B1.csv")
        return httpx.Response(200, text=csv_body)

    outcomes, audit = load_football_data_outcomes(
        silver_dir,
        cache_dir=cache_dir,
        provider_slugs=["oddspapi_historical"],
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert audit["fixtures_matched"] == 1
    assert audit["seasons_loaded"] == ["2627"]
    assert audit["leagues_loaded"] == ["B1"]

    ledger_settled, scorecard_df = run_ab_experiment(
        cfg,
        silver_dir,
        outcomes=outcomes,
        ledger_path=ledger_path,
        git_sha="newsha9",
    )
    assert ledger_settled.height == 3
    assert set(ledger_settled["status"].to_list()) == {"SETTLED"}
    assert set(ledger_settled["git_sha"].to_list()) == {"origsha"}
    sc = {r["variant_id"]: r for r in scorecard_df.to_dicts()}
    assert sc["fav"]["roi"] == pytest.approx(0.90)
    assert sc["ah"]["roi"] == pytest.approx(1.04)
    assert sc["ou"]["roi"] == pytest.approx(0.98)
    assert sc["fav"]["mean_clv"] > 0.0
    assert sc["ah"]["max_drawdown"] == pytest.approx(0.0)
