import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from types import SimpleNamespace

from alpaca.common.exceptions import APIError
from helpers import buy, client, fake_prices, register_and_login, use_market_prices

import config
import market_data
import models
import routers.leaderboard as leaderboard_router
from database import SessionLocal


def _set_user_created_at(username: str, created_at: datetime) -> None:
    with SessionLocal() as db:
        user = db.query(models.User).filter(models.User.username == username).first()
        user.created_at = created_at
        db.commit()


def _use_spy_daily_bars(monkeypatch, closes_by_date: dict[date, float]):
    """Fake Alpaca daily bars for SPY with explicit ET dates and closes."""
    bar_calls = []

    def fake_bars(req):
        bar_calls.append(req)
        bars = [
            SimpleNamespace(
                timestamp=datetime(day.year, day.month, day.day, 20, 0, tzinfo=timezone.utc),
                close=price,
                volume=1_000_000,
            )
            for day, price in sorted(closes_by_date.items())
        ]
        return {"SPY": bars}

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", fake_bars)
    return bar_calls


def test_leaderboard_ranks_by_total_equity(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0, "MSFT": 100.0})
    buy(register_and_login("alice"), "AAPL", 10)   # AAPL will rise
    headers = register_and_login("bob")            # bob keeps all cash
    buy(register_and_login("carol"), "MSFT", 10)   # MSFT will fall
    use_market_prices(monkeypatch, {"AAPL": 150.0, "MSFT": 50.0})

    resp = client.get("/leaderboard", headers=headers)
    assert resp.status_code == 200
    assert [entry["username"] for entry in resp.json()["entries"]] == ["alice", "bob", "carol"]


def test_leaderboard_tied_members_share_rank(monkeypatch):
    use_market_prices(monkeypatch, {})
    register_and_login("dave")
    headers = register_and_login("erin")
    resp = client.get("/leaderboard", headers=headers)
    assert resp.status_code == 200
    assert [entry["rank"] for entry in resp.json()["entries"]] == [1, 1]


def test_leaderboard_reports_my_rank(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0})
    buy(register_and_login("frank"), "AAPL", 10)
    headers = register_and_login("grace")
    use_market_prices(monkeypatch, {"AAPL": 150.0})

    resp = client.get("/leaderboard", headers=headers)
    assert resp.json()["my_rank"] == 2


def test_leaderboard_only_shows_public_fields(monkeypatch):
    use_market_prices(monkeypatch, {})
    headers = register_and_login("heidi")
    resp = client.get("/leaderboard", headers=headers)
    assert set(resp.json()["entries"][0]) == {
        "rank",
        "username",
        "total_equity",
        "return_percent",
        "is_benchmark",
        "benchmark_symbol",
        "spy_return_since_join_pct",
        "alpha_vs_sp500_pct",
        "is_beating_sp500",
        "join_date",
    }


def test_leaderboard_fetches_all_prices_in_one_request(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0, "MSFT": 100.0})
    buy(register_and_login("ivan"), "AAPL", 1)
    headers = register_and_login("judy")
    buy(headers, "MSFT", 1)
    market_data.clear_bars_caches()

    calls = []

    def counting_fake(req):
        calls.append(req)
        return fake_prices({"AAPL": 100.0, "MSFT": 100.0, "SPY": 500.0})(req)

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_latest_trade", counting_fake)
    client.get("/leaderboard", headers=headers)
    assert len(calls) == 1
    assert set(calls[0].symbol_or_symbols) == {"AAPL", "MSFT", "SPY"}


def test_leaderboard_requires_login():
    resp = client.get("/leaderboard")
    assert resp.status_code == 401


def test_leaderboard_spy_benchmark_and_per_analyst_alpha(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0, "MSFT": 100.0, "SPY": 500.0})
    alice_h = register_and_login("alice")
    bob_h = register_and_login("bob")
    carol_h = register_and_login("carol")

    buy(alice_h, "AAPL", 50)  # $5,000 in AAPL -> +20% -> $11,000 (+10%)
    buy(carol_h, "MSFT", 50)  # $5,000 in MSFT -> -10% -> $9,500 (-5%)

    # Alice joined on Saturday 2025-01-04 (snaps to Monday 2025-01-06 @ SPY 500)
    # Bob joined on Wednesday 2025-01-08 @ SPY 520
    # Carol joined on 2025-01-06 @ SPY 500
    _set_user_created_at("alice", datetime(2025, 1, 4, 15, 0))
    _set_user_created_at("bob", datetime(2025, 1, 8, 15, 0))
    _set_user_created_at("carol", datetime(2025, 1, 6, 15, 0))

    _use_spy_daily_bars(
        monkeypatch,
        {
            date(2025, 1, 6): 500.0,
            date(2025, 1, 7): 510.0,
            date(2025, 1, 8): 520.0,
            date(2025, 1, 9): 525.0,
        },
    )
    market_data.clear_bars_caches()
    use_market_prices(monkeypatch, {"AAPL": 120.0, "MSFT": 90.0, "SPY": 530.0})
    # Re-apply SPY daily bars because use_market_prices doesn't overwrite custom get_stock_bars
    _use_spy_daily_bars(
        monkeypatch,
        {
            date(2025, 1, 6): 500.0,
            date(2025, 1, 7): 510.0,
            date(2025, 1, 8): 520.0,
            date(2025, 1, 9): 525.0,
        },
    )

    resp = client.get("/leaderboard", headers=bob_h)
    assert resp.status_code == 200
    data = resp.json()

    # SPY cohort start: 2025-01-06 @ 500 -> live 530 => +6.00%, value $10,600.00
    # Ordering by total_equity: alice ($11,000, #1), SPY ($10,600, rank None), bob ($10,000, #2), carol ($9,500, #3)
    assert [e["username"] for e in data["entries"]] == [
        "alice",
        "S&P 500 (Buy & Hold)",
        "bob",
        "carol",
    ]
    assert [e["rank"] for e in data["entries"]] == [1, None, 2, 3]
    assert data["my_rank"] == 2
    assert data["total_members"] == 3  # excludes synthetic SPY row

    spy_row = data["entries"][1]
    assert spy_row["is_benchmark"] is True
    assert spy_row["benchmark_symbol"] == "SPY"
    assert spy_row["total_equity"] == 10600.0
    assert spy_row["return_percent"] == 6.0
    assert spy_row["alpha_vs_sp500_pct"] == 0.0
    assert spy_row["is_beating_sp500"] is None

    # Per-analyst alpha:
    # alice: return +10.00%, SPY since 2025-01-06 = +6.00% -> alpha +4.00% (beating)
    alice_row = data["entries"][0]
    assert alice_row["spy_return_since_join_pct"] == 6.0
    assert alice_row["alpha_vs_sp500_pct"] == 4.0
    assert alice_row["is_beating_sp500"] is True

    # bob: return 0.00%, SPY since 2025-01-08 (520 -> 530) = +1.92% -> alpha -1.92% (trailing)
    bob_row = data["entries"][2]
    assert bob_row["spy_return_since_join_pct"] == 1.92
    assert bob_row["alpha_vs_sp500_pct"] == -1.92
    assert bob_row["is_beating_sp500"] is False

    # carol: return -5.00%, SPY since 2025-01-06 = +6.00% -> alpha -11.00% (trailing)
    carol_row = data["entries"][3]
    assert carol_row["spy_return_since_join_pct"] == 6.0
    assert carol_row["alpha_vs_sp500_pct"] == -11.0
    assert carol_row["is_beating_sp500"] is False

    summary = data["benchmark_summary"]
    assert summary["symbol"] == "SPY"
    assert summary["anchor_date"] == "2025-01-06"
    assert summary["current_value"] == 10600.0
    assert summary["total_return"] == 600.0
    assert summary["total_return_pct"] == 6.0
    assert summary["analysts_beating_count"] == 1
    assert summary["total_analysts"] == 3
    assert summary["beating_pct"] == 33.3


def test_leaderboard_joined_after_latest_spy_bar_has_zero_spy_return(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0, "SPY": 530.0})
    headers = register_and_login("newbie")
    buy(headers, "AAPL", 10)
    # Joined in the future / after the last settled SPY trading day
    _set_user_created_at("newbie", datetime(2026, 12, 30, 15, 0))

    market_data.clear_bars_caches()
    use_market_prices(monkeypatch, {"AAPL": 110.0, "SPY": 530.0})
    _use_spy_daily_bars(monkeypatch, {date(2025, 1, 6): 500.0})

    resp = client.get("/leaderboard", headers=headers)
    assert resp.status_code == 200
    human = next(e for e in resp.json()["entries"] if not e["is_benchmark"])
    assert human["return_percent"] == 1.0
    assert human["spy_return_since_join_pct"] == 0.0
    assert human["alpha_vs_sp500_pct"] == 1.0
    assert human["is_beating_sp500"] is True


def test_leaderboard_respects_fund_start_date_override(monkeypatch):
    monkeypatch.setattr(config, "FUND_START_DATE", date(2025, 1, 8))
    use_market_prices(monkeypatch, {"SPY": 550.0})
    headers = register_and_login("founder")
    _set_user_created_at("founder", datetime(2025, 1, 6, 15, 0))
    _use_spy_daily_bars(
        monkeypatch,
        {
            date(2025, 1, 6): 500.0,
            date(2025, 1, 8): 520.0,
        },
    )

    resp = client.get("/leaderboard", headers=headers)
    assert resp.status_code == 200
    summary = resp.json()["benchmark_summary"]
    assert summary["anchor_date"] == "2025-01-08"
    # (550 / 520 - 1) * 100 = 5.77%
    assert summary["total_return_pct"] == 5.77


def test_leaderboard_falls_back_to_latest_spy_daily_close_when_live_quote_missing(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0})  # No SPY in live trades
    headers = register_and_login("solo")
    buy(headers, "AAPL", 10)
    _set_user_created_at("solo", datetime(2025, 1, 6, 15, 0))
    _use_spy_daily_bars(
        monkeypatch,
        {
            date(2025, 1, 6): 500.0,
            date(2025, 1, 7): 510.0,
        },
    )

    resp = client.get("/leaderboard", headers=headers)
    assert resp.status_code == 200
    summary = resp.json()["benchmark_summary"]
    assert summary["current_value"] == 10200.0
    assert summary["total_return_pct"] == 2.0


def test_leaderboard_shared_cache_and_refresh_cooldown(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0, "SPY": 500.0})
    h1 = register_and_login("u1")
    h2 = register_and_login("u2")
    buy(h1, "AAPL", 10)
    market_data.clear_bars_caches()

    trade_calls = []

    def counting_trade(req):
        trade_calls.append(req)
        return fake_prices({"AAPL": 105.0, "SPY": 505.0})(req)

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_latest_trade", counting_trade)
    _use_spy_daily_bars(monkeypatch, {date(2025, 1, 6): 500.0})

    r1 = client.get("/leaderboard", headers=h1)
    assert r1.status_code == 200
    assert r1.json()["cache_source"] == "live"
    assert len(trade_calls) == 1

    # Second member hits shared RAM cache -> 0 new Alpaca calls
    r2 = client.get("/leaderboard", headers=h2)
    assert r2.status_code == 200
    assert r2.json()["cache_source"] == "ram"
    assert r2.json()["my_rank"] == 2
    assert len(trade_calls) == 1

    # Force refresh within 30s cooldown still serves RAM cache
    r3 = client.get("/leaderboard?force=true", headers=h1)
    assert r3.status_code == 200
    assert r3.json()["cache_source"] == "ram"
    assert len(trade_calls) == 1

    # Expire cooldown and latest_price_cache -> force=true fetches live
    leaderboard_router._last_live_fetch_at["all"] = time.monotonic() - 60
    market_data.clear_bars_caches()
    r4 = client.get("/leaderboard?force=true", headers=h1)
    assert r4.status_code == 200
    assert r4.json()["cache_source"] == "live"
    assert len(trade_calls) == 2


def test_leaderboard_single_flight_coalesces_concurrent_requests(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0, "SPY": 500.0})
    headers = register_and_login("concurrent")
    buy(headers, "AAPL", 5)
    market_data.clear_bars_caches()

    trade_calls = []
    lock = threading.Lock()

    def slow_trade(req):
        time.sleep(0.05)
        with lock:
            trade_calls.append(req)
        return fake_prices({"AAPL": 110.0, "SPY": 510.0})(req)

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_latest_trade", slow_trade)
    _use_spy_daily_bars(monkeypatch, {date(2025, 1, 6): 500.0})

    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _: client.get("/leaderboard", headers=headers), range(6)))

    assert all(r.status_code == 200 for r in responses)
    assert len(trade_calls) == 1
    sources = [r.json()["cache_source"] for r in responses]
    assert sources.count("live") == 1
    assert sources.count("ram") == 5


def test_leaderboard_returns_stale_cache_on_alpaca_outage(monkeypatch):
    use_market_prices(monkeypatch, {"AAPL": 100.0, "SPY": 500.0})
    headers = register_and_login("resilient")
    buy(headers, "AAPL", 10)
    _use_spy_daily_bars(monkeypatch, {date(2025, 1, 6): 500.0})

    r1 = client.get("/leaderboard", headers=headers)
    assert r1.status_code == 200
    assert r1.json()["is_stale"] is False

    # Simulate TTL expiration + Alpaca 429 rate limit
    leaderboard_router.leaderboard_cache.clear()
    market_data.clear_bars_caches()

    def fail_429(req):
        raise APIError('{"message": "rate limit exceeded"}')

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_latest_trade", fail_429)

    r2 = client.get("/leaderboard", headers=headers)
    assert r2.status_code == 200
    body = r2.json()
    assert body["is_stale"] is True
    assert body["cache_source"] == "stale"
    assert body["my_rank"] == 1
