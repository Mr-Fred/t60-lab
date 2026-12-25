"""Free Football-Data.co.uk match-score loader and OddsPapi fixture settlement bridge.

Reuses ``t60_lab.datasets.fetch_football_data_csv`` (cached under ``<data_dir>/reference``)
without editing any Move #1 module. Strictly research & paper-trading settlement ONLY.
"""

from __future__ import annotations

import datetime as dt
import difflib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import polars as pl

from t60_lab.contracts import FIXTURES_SCHEMA
from t60_lab.datasets import (
    FOOTBALL_DATA_SCHEMA,
    LEAGUE_COHORTS,
    TEAM_ALIAS_MAP,
    fetch_football_data_csv,
    normalize_team_name,
)
from t60_lab.storage import parse_utc_iso

# Normalized OddsPapi club name -> normalized Football-Data.co.uk club name
ODDSPAPI_TO_FD_ALIASES: dict[str, str] = {
    # B1 (Belgium)
    "st truidense vv": "st truiden",
    "union saint gilloise": "st gilloise",
    "sv zulte waregem": "waregem",
    "yellow red kv mechelen": "mechelen",
    "royal antwerp fc": "antwerp",
    "standard liege": "standard",
    # D1 (Germany)
    "1 fc cologne": "fc koln",
    "fc cologne": "fc koln",
    "borussia monchengladbach": "m gladbach",
    "eintracht frankfurt": "ein frankfurt",
    "hamburger sv": "hamburg",
    "fsv mainz": "mainz",
    "fsv mainz 05": "mainz",
    # SP1 (Spain)
    "atletico madrid": "ath madrid",
    "athletic bilbao": "ath bilbao",
    "espanyol barcelona": "espanol",
    "rc deportivo de a coruna": "la coruna",
    "real sociedad san sebastian": "sociedad",
    "real betis seville": "betis",
    "rayo vallecano": "vallecano",
    "rc celta de vigo": "celta",
    "racing santander": "santander",
    # N1 (Netherlands)
    "fortuna sittard": "for sittard",
    "nec nijmegen": "nijmegen",
    "ado den haag": "den haag",
    "pec zwolle": "zwolle",
    "fc twente enschede": "twente",
    "feyenoord rotterdam": "feyenoord",
    "ajax amsterdam": "ajax",
    "excelsior rotterdam": "excelsior",
    "willem ii tilburg": "willem ii",
    # P1 (Portugal)
    "sporting cp": "sp lisbon",
    "sc braga": "sp braga",
    "vitoria sc guimaraes": "guimaraes",
    "casa pia lisbon": "casa pia",
    "gil vicente barcelos": "gil vicente",
    "fc alverca sad": "alverca",
    "nacional da madeira": "nacional",
    "estrela amadora": "estrela",
    "maritimo madeira": "maritimo",
    "santa clara azores": "santa clara",
    "estoril praia": "estoril",
    "academico de viseu fc": "academico viseu",
    # I1 (Italy)
    "inter milano": "inter",
    "lazio rome": "lazio",
    "juventus turin": "juventus",
    "ssc napoli": "napoli",
    "as roma": "roma",
    "ac milan": "milan",
    "como 1907": "como",
    # F1 (France)
    "paris saint germain": "paris sg",
    "olympique lyonnais": "lyon",
    "olympique marseille": "marseille",
    "as monaco": "monaco",
    "lille osc": "lille",
    "stade rennais": "rennes",
    "rc lens": "lens",
    "ogc nice": "nice",
    "rc strasbourg": "strasbourg",
    "stade brestois": "brest",
    "as saint etienne": "st etienne",
}

_STRIP_TOKENS: frozenset[str] = frozenset(
    {
        "fc",
        "cf",
        "sc",
        "ac",
        "sv",
        "rc",
        "cd",
        "ud",
        "sd",
        "kv",
        "kvc",
        "kaa",
        "krc",
        "rsc",
        "sk",
        "vv",
        "bc",
        "cfc",
        "sad",
        "tsg",
        "vfl",
        "vfb",
        "fsv",
        "ca",
        "us",
        "sl",
        "ogc",
        "as",
        "de",
        "da",
        "la",
        "royal",
    }
)


def season_code_for_date(match_date: dt.date) -> str:
    """Return Football-Data.co.uk 4-digit season code (e.g. ``2026-12-20 -> '2627'``)."""
    start_year = match_date.year if match_date.month >= 7 else match_date.year - 1
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def _canonical_tokens(norm_name: str) -> list[str]:
    return [tok for tok in norm_name.split() if tok and tok not in _STRIP_TOKENS]


def _team_similarity(op_name: str, fd_name: str) -> float:
    op_clean = normalize_team_name(op_name)
    fd_clean = normalize_team_name(fd_name)
    if not op_clean or not fd_clean:
        return 0.0
    if op_clean == fd_clean:
        return 1.0

    # Check OddsPapi->FD overrides and Move #1 TEAM_ALIAS_MAP
    op_mapped = ODDSPAPI_TO_FD_ALIASES.get(op_clean, op_clean)
    if op_mapped == fd_clean:
        return 0.98
    op_alias = normalize_team_name(TEAM_ALIAS_MAP.get(op_name.strip(), ""))
    fd_alias = normalize_team_name(TEAM_ALIAS_MAP.get(fd_name.strip(), ""))
    if (op_alias and op_alias == fd_clean) or (fd_alias and op_clean == fd_alias):
        return 0.98
    if op_alias and fd_alias and op_alias == fd_alias:
        return 0.98

    op_toks = _canonical_tokens(op_mapped)
    fd_toks = _canonical_tokens(fd_clean)
    if op_toks and fd_toks:
        if op_toks == fd_toks:
            return 0.95
        s_op, s_fd = set(op_toks), set(fd_toks)
        shorter, longer = (s_op, s_fd) if len(s_op) <= len(s_fd) else (s_fd, s_op)
        if shorter and shorter <= longer:
            return 0.90

    return difflib.SequenceMatcher(None, op_mapped, fd_clean).ratio()


def match_fixtures_to_fd_outcomes(
    fixtures_df: pl.DataFrame,
    fd_df: pl.DataFrame,
    *,
    max_day_delta: int = 1,
    min_team_score: float = 0.72,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Match Silver fixtures to settled Football-Data.co.uk rows by league, date, and teams."""
    if fixtures_df.height == 0 or fd_df.height == 0:
        total = fixtures_df.unique(subset=["fixture_id"]).height if fixtures_df.height else 0
        return {}, {
            "fixtures_total": total,
            "fixtures_matched": 0,
            "match_rate": 0.0 if total else None,
            "unmatched": [],
        }

    fx_dedup = fixtures_df.sort("ingested_at_utc").unique(subset=["fixture_id"], keep="last")
    valid_fd = fd_df.filter(
        pl.col("match_date").is_not_null()
        & pl.col("fthg").is_not_null()
        & pl.col("ftag").is_not_null()
        & pl.col("ftr").is_in(["H", "D", "A"])
    )
    fd_by_div: dict[str, list[dict[str, Any]]] = {}
    for row in valid_fd.select(
        "div", "match_date", "home_team", "away_team", "fthg", "ftag", "ftr"
    ).iter_rows(named=True):
        fd_by_div.setdefault(str(row["div"]), []).append(row)

    outcomes: dict[str, dict[str, Any]] = {}
    unmatched: list[dict[str, str]] = []
    for fx in fx_dedup.select(
        "fixture_id", "league_code", "kickoff_utc", "home_team", "away_team"
    ).iter_rows(named=True):
        fid = str(fx["fixture_id"])
        lg = str(fx["league_code"])
        ko_date = parse_utc_iso(str(fx["kickoff_utc"])).date()
        op_home = str(fx["home_team"])
        op_away = str(fx["away_team"])

        best_key: tuple[int, float] | None = None
        best_row: dict[str, Any] | None = None
        for cand in fd_by_div.get(lg, ()):
            day_delta = abs((cand["match_date"] - ko_date).days)
            if day_delta > max_day_delta:
                continue
            hs = _team_similarity(op_home, str(cand["home_team"]))
            aws = _team_similarity(op_away, str(cand["away_team"]))
            if hs < min_team_score or aws < min_team_score:
                continue
            rank_key = (-day_delta, hs + aws)
            if best_key is None or rank_key > best_key:
                best_key = rank_key
                best_row = cand

        if best_row is not None:
            outcomes[fid] = {
                "fthg": int(best_row["fthg"]),
                "ftag": int(best_row["ftag"]),
                "ftr": str(best_row["ftr"]),
                "match_date": best_row["match_date"].isoformat(),
                "fd_home": str(best_row["home_team"]),
                "fd_away": str(best_row["away_team"]),
            }
        else:
            unmatched.append(
                {
                    "fixture_id": fid,
                    "league_code": lg,
                    "kickoff_date": ko_date.isoformat(),
                    "home_team": op_home,
                    "away_team": op_away,
                }
            )

    total = fx_dedup.height
    matched = len(outcomes)
    return outcomes, {
        "fixtures_total": total,
        "fixtures_matched": matched,
        "match_rate": round(matched / total, 4) if total else None,
        "unmatched": unmatched,
    }


def load_football_data_outcomes(
    silver_dir: Path,
    *,
    cache_dir: Path | None = None,
    provider_slugs: Sequence[str] | None = None,
    refresh: bool = False,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Load/cache Football-Data.co.uk CSVs covering ``silver_dir/fixtures`` and match scores."""
    fx_dir = Path(silver_dir) / "fixtures"
    if not fx_dir.exists():
        return {}, {
            "fixtures_total": 0,
            "fixtures_matched": 0,
            "match_rate": None,
            "seasons_loaded": [],
            "leagues_loaded": [],
            "download_errors": [],
            "unmatched": [],
        }
    fx_files = sorted(fx_dir.glob("*.parquet"))
    if not fx_files:
        return {}, {
            "fixtures_total": 0,
            "fixtures_matched": 0,
            "match_rate": None,
            "seasons_loaded": [],
            "leagues_loaded": [],
            "download_errors": [],
            "unmatched": [],
        }

    fx_df = pl.concat([pl.read_parquet(p).cast(FIXTURES_SCHEMA) for p in fx_files], how="vertical")
    if provider_slugs:
        fx_df = fx_df.filter(pl.col("provider_slug").is_in(list(provider_slugs)))
    fx_df = fx_df.filter(pl.col("league_code").is_in(list(LEAGUE_COHORTS.keys())))
    if fx_df.height == 0:
        return {}, {
            "fixtures_total": 0,
            "fixtures_matched": 0,
            "match_rate": None,
            "seasons_loaded": [],
            "leagues_loaded": [],
            "download_errors": [],
            "unmatched": [],
        }

    pairs: set[tuple[str, str]] = set()
    for row in fx_df.select("league_code", "kickoff_utc").iter_rows(named=True):
        ko_date = parse_utc_iso(str(row["kickoff_utc"])).date()
        pairs.add((season_code_for_date(ko_date), str(row["league_code"])))

    eff_cache = Path(cache_dir) if cache_dir is not None else Path(silver_dir).parent / "reference"
    fd_frames: list[pl.DataFrame] = []
    download_errors: list[dict[str, str]] = []
    seasons_loaded: set[str] = set()
    leagues_loaded: set[str] = set()

    for season, div in sorted(pairs):
        try:
            df, _ = fetch_football_data_csv(
                season=season,
                div=div,
                cache_dir=eff_cache,
                client=client,
                refresh=refresh,
                timeout=timeout,
            )
            fd_frames.append(df)
            seasons_loaded.add(season)
            leagues_loaded.add(div)
        except httpx.HTTPError as exc:
            download_errors.append(
                {"season": season, "div": div, "error": f"{type(exc).__name__}: {exc}"}
            )

    fd_df = (
        pl.concat(fd_frames, how="vertical")
        if fd_frames
        else pl.DataFrame(schema=FOOTBALL_DATA_SCHEMA)
    )
    outcomes, audit = match_fixtures_to_fd_outcomes(fx_df, fd_df)
    audit["seasons_loaded"] = sorted(seasons_loaded)
    audit["leagues_loaded"] = sorted(leagues_loaded)
    audit["download_errors"] = download_errors
    return outcomes, audit
