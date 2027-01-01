"""Live OddsPapi v4 contract regression tests (offline MockTransport)."""

from __future__ import annotations

import math

import httpx
import pytest

from t60_lab.providers import OddsPapiHistoricalProvider, parse_oddspapi_historical_odds
from t60_lab.providers.oddspapi import _OddsPapiSession, _parse_market_meta


def test_oddspapi_live_market_catalog_parsing_and_outcome_fallback() -> None:
    market_catalog = {
        "1010": {
            "marketId": 1010,
            "marketName": "Over Under Full Time",
            "marketType": "totals",
            "period": "fulltime",
            "statType": "score",
            "handicap": 2.5,
            "playerProp": False,
            "outcomes": [
                {"outcomeId": 1010, "outcomeName": "Over"},
                {"outcomeId": 1011, "outcomeName": "Under"},
            ],
        },
        "10228": {
            "marketId": 10228,
            "marketName": "Over Under Team 1",
            "marketType": "teamtotals-team1",
            "period": "fulltime",
            "statType": "score",
            "handicap": 2.5,
            "playerProp": False,
        },
        "1068": {
            "marketId": 1068,
            "marketName": "Asian Handicap",
            "marketType": "spreads",
            "period": "fulltime",
            "statType": "score",
            "handicap": -0.5,
            "playerProp": False,
            "outcomes": [
                {"outcomeId": 1068, "outcomeName": "1"},
                {"outcomeId": 1069, "outcomeName": "2"},
            ],
        },
        "10564": {
            "marketId": 10564,
            "marketName": "Asian Handicap First Half",
            "marketType": "spreads",
            "period": "p1",
            "statType": "score",
            "handicap": -0.5,
            "playerProp": False,
        },
        "10845": {
            "marketId": 10845,
            "marketName": "Corners - Handicap",
            "marketType": "spreads",
            "period": "fulltime",
            "statType": "corners",
            "handicap": -1.5,
            "playerProp": False,
        },
        "10122": {
            "marketId": 10122,
            "marketName": "European Handicap",
            "marketType": "spreads-european",
            "period": "fulltime",
            "statType": "score",
            "handicap": 1.0,
            "playerProp": False,
        },
        "99901": {
            "marketId": 99901,
            "marketName": "Over Under Full Time",
            "marketType": "totals",
            "period": "fulltime",
            "statType": "score",
            "handicap": 2.5,
            "playerProp": True,
        },
    }

    assert _parse_market_meta("1010", market_catalog) == ("ou_2.5", 2.5)
    assert _parse_market_meta("10228", market_catalog) == ("market_10228", 2.5)
    assert _parse_market_meta("1068", market_catalog) == ("ah", -0.5)
    assert _parse_market_meta("10564", market_catalog) == ("market_10564", -0.5)
    assert _parse_market_meta("10845", market_catalog) == ("market_10845", -1.5)
    assert _parse_market_meta("10122", market_catalog) == ("market_10122", 1.0)
    assert _parse_market_meta("99901", market_catalog) == ("market_99901", 2.5)

    # Omitted outcomeName falls back to catalog outcomes
    payload = {
        "bookmakerOdds": {
            "pinnacle+30": {
                "bookmakerIsActive": True,
                "markets": {
                    "1010": {
                        "outcomes": {
                            "1010": {
                                "players": {
                                    "0": [{"price": 1.92, "createdAt": "2026-10-18T13:00:00Z"}]
                                }
                            },
                            "1011": {
                                "players": {
                                    "0": [{"price": 1.98, "createdAt": "2026-10-18T13:00:00Z"}]
                                }
                            },
                        }
                    },
                    "1068": {
                        "outcomes": {
                            "1068": {
                                "players": {
                                    "0": [{"price": 1.85, "createdAt": "2026-10-18T13:00:00Z"}]
                                }
                            },
                            "1069": {
                                "players": {
                                    "0": [{"price": 2.05, "createdAt": "2026-10-18T13:00:00Z"}]
                                }
                            },
                        }
                    },
                },
            }
        }
    }
    ticks = parse_oddspapi_historical_odds(
        payload,
        fixture_id="fx_live_shape",
        league_code="B1",
        provider_slug="oddspapi_historical",
        market_catalog=market_catalog,
    )
    keys = {(t.market_id, t.market_key, t.line, t.outcome_key) for t in ticks}
    assert keys == {
        ("1010", "ou_2.5", 2.5, "O"),
        ("1010", "ou_2.5", 2.5, "U"),
        ("1068", "ah", -0.5, "H"),
        ("1068", "ah", -0.5, "A"),
    }


def test_oddspapi_live_historical_bookmakers_key_betfair_isolation_404_and_ordering() -> None:
    seen_calls: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v4/account":
            return httpx.Response(
                200,
                json={
                    "subscriptions": [{"request_limit": 250, "request_count": 4, "is_active": True}]
                },
            )
        if path == "/v4/bookmakers":
            return httpx.Response(
                200,
                json=[
                    {"slug": "pinnacle+30", "bookmakerName": "Pinnacle +30", "cloneOf": None},
                    {"slug": "betfair-ex", "bookmakerName": "BetFair Exchange", "cloneOf": None},
                    {"slug": "bet365", "bookmakerName": "bet365", "cloneOf": None},
                ],
            )
        if path == "/v4/markets":
            return httpx.Response(
                200,
                json=[
                    {
                        "marketId": 101,
                        "marketName": "Full Time Result",
                        "marketType": "1x2",
                        "period": "fulltime",
                        "statType": "score",
                        "playerProp": False,
                        "outcomes": [{"outcomeId": 101, "outcomeName": "1"}],
                    }
                ],
            )
        if path == "/v4/tournaments":
            return httpx.Response(
                200,
                json=[
                    {"tournamentId": 38, "tournamentName": "Pro League", "categoryName": "Belgium"}
                ],
            )
        if path == "/v4/fixtures":
            return httpx.Response(
                200,
                json=[
                    {
                        "fixtureId": "old_2024",
                        "startTime": "2024-07-26T18:45:00.000Z",
                        "statusId": 2,
                    },
                    {
                        "fixtureId": "new_2026",
                        "startTime": "2026-12-20T18:15:00.000Z",
                        "statusId": 2,
                    },
                ],
            )
        if path == "/v4/historical-odds":
            params = dict(request.url.params)
            seen_calls.append({k: v for k, v in params.items() if k != "apiKey"})
            if params.get("fixtureId") == "old_2024":
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
            if "betfair-ex" in params.get("bookmakers", "") and (
                "," in params.get("bookmakers", "") or "outcomeId" not in params
            ):
                return httpx.Response(400, json={"error": {"code": "INVALID_PARAMETER"}})
            book = params["bookmakers"].split(",")[0]
            return httpx.Response(
                200,
                json={
                    "fixtureId": params["fixtureId"],
                    "bookmakers": {
                        book: {
                            "markets": {
                                "101": {
                                    "outcomes": {
                                        "101": {
                                            "players": {
                                                "0": [
                                                    {
                                                        "price": 1.95,
                                                        "createdAt": "2026-12-20T17:00:00Z",
                                                        "active": True,
                                                    }
                                                ]
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    },
                },
            )
        return httpx.Response(404)

    session = _OddsPapiSession(
        api_key="DUMMY",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep_fn=lambda _: None,
    )
    hist = OddsPapiHistoricalProvider(session=session)

    # Settled fixtures sort newest-first so --max-fixtures 1 selects the latest match
    fxs = hist.fetch_fixtures(["B1"], status_id=2)
    assert [f.fixture_id for f in fxs] == ["new_2026", "old_2024"]

    # Default multi-market historical sweep strips betfair-ex from batchable books (no HTTP 400)
    # and parses live top-level "bookmakers" key cleanly.
    ticks = hist.fetch_odds(
        "new_2026", bookmakers=["pinnacle+30", "betfair-ex", "bet365"], league_code="B1"
    )
    assert len(ticks) == 1
    assert seen_calls == [{"fixtureId": "new_2026", "bookmakers": "pinnacle+30,bet365"}]

    # Opt-in exchange_outcome_ids queries betfair-ex individually with outcomeId
    seen_calls.clear()
    ticks_bf = hist.fetch_odds(
        "new_2026",
        bookmakers=["betfair-ex"],
        league_code="B1",
        exchange_outcome_ids=("101",),
    )
    assert len(ticks_bf) == 1
    assert seen_calls == [{"fixtureId": "new_2026", "bookmakers": "betfair-ex", "outcomeId": "101"}]

    # HTTP 404 on expired/untracked fixture returns [] gracefully without crashing
    assert hist.fetch_odds("old_2024", bookmakers=["pinnacle+30"], league_code="B1") == []


def test_oddspapi_transient_timeout_retries_cleanly() -> None:
    calls = [0]
    sleeps: list[float] = []

    def flaky_handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] == 1:
            raise httpx.ReadTimeout(f"timeout on {request.url}", request=request)
        return httpx.Response(200, json={"bookmakers": {}})

    session = _OddsPapiSession(
        api_key="SUPER_SECRET_KEY",
        client=httpx.Client(transport=httpx.MockTransport(flaky_handler)),
        sleep_fn=sleeps.append,
    )
    payload, status, _ = session.request_json("/v4/historical-odds", zero_quota=True)
    assert status == 200
    assert payload == {"bookmakers": {}}
    assert calls[0] == 2
    assert sleeps[0] == 2.0
    assert len(sleeps) == 2
    assert math.isclose(sleeps[1], 3.2, abs_tol=0.05)

    def always_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout on {request.url}", request=request)

    failing = _OddsPapiSession(
        api_key="SUPER_SECRET_KEY",
        client=httpx.Client(transport=httpx.MockTransport(always_timeout)),
        sleep_fn=lambda _: None,
        max_retries_429=1,
    )
    with pytest.raises(RuntimeError) as exc_info:
        failing.request_json("/v4/historical-odds", zero_quota=True)
    assert "SUPER_SECRET_KEY" not in str(exc_info.value)
    assert "REDACTED" in str(exc_info.value)


def test_oddspapi_headerless_transient_429_retries_while_limit_exceeded_fails_fast() -> None:
    from t60_lab.storage import QuotaExceededError

    calls = [0]
    sleeps: list[float] = []

    def transient_429_handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        if calls[0] == 1:
            return httpx.Response(429, json={"error": "rate_limited"})
        return httpx.Response(200, json={"bookmakers": {}})

    session = _OddsPapiSession(
        api_key="SUPER_SECRET_KEY",
        client=httpx.Client(transport=httpx.MockTransport(transient_429_handler)),
        sleep_fn=sleeps.append,
    )
    payload, status, _ = session.request_json("/v4/historical-odds", zero_quota=True)
    assert status == 200
    assert payload == {"bookmakers": {}}
    assert calls[0] == 2
    assert any(math.isclose(s, 5.0, abs_tol=1e-6) for s in sleeps)

    hard_sleeps: list[float] = []

    def hard_limit_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"code": "REQUEST_LIMIT_EXCEEDED"})

    hard_session = _OddsPapiSession(
        api_key="SUPER_SECRET_KEY",
        client=httpx.Client(transport=httpx.MockTransport(hard_limit_handler)),
        sleep_fn=hard_sleeps.append,
    )
    with pytest.raises(QuotaExceededError):
        hard_session.request_json("/v4/historical-odds", zero_quota=True)
    assert hard_sleeps == []
