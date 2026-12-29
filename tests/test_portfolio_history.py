"""Tests for GET /portfolio/history transaction replay, SPY benchmark scaling, and Daily P/L."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from alpaca.data.enums import Adjustment
from helpers import (
    alpaca_dividend,
    alpaca_split,
    buy,
    client,
    move_trades_to,
    register_and_login,
    run_corporate_actions,
    sell,
    use_corporate_actions,
    use_market_prices,
)

import market_data
import models
from database import SessionLocal
from portfolio_history import build_portfolio_history, calculate_daily_pl

ET = ZoneInfo("America/New_York")


def _utc_close_ts(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 20, 0, tzinfo=timezone.utc)


def _bar(day: date, close: float, volume: int = 100000):
    return SimpleNamespace(timestamp=_utc_close_ts(day), close=close, volume=volume)


def _naive_utc_from_et(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ET).astimezone(timezone.utc).replace(tzinfo=None)


def test_portfolio_history_requires_login_and_valid_range():
    assert client.get("/portfolio/history").status_code == 401
    headers = register_and_login("hist_auth")
    assert client.get("/portfolio/history?range=5Y", headers=headers).status_code == 422


def test_zero_trade_and_weekend_join_baseline():
    # Pure replay when member joins on a Saturday with 0 trades and no SPY bars yet on/after join day
    saturday_join = _naive_utc_from_et(2026, 12, 26, 11, 0)
    user = SimpleNamespace(created_at=saturday_join)
    points = build_portfolio_history(
        user=user,
        transactions=[],
        close_prices_by_symbol={},
        spy_closes={date(2026, 12, 24): 590.0},
        end_date=date(2026, 12, 24),
    )
    assert len(points) == 1
    assert points[0].portfolio_value == 10000.0
    assert points[0].cash == 10000.0
    assert points[0].invested_value == 0.0
    assert points[0].benchmark_value == 10000.0


def test_evening_et_trade_lands_on_correct_ny_trading_day():
    # 2026-12-01 21:30 ET is already 2026-12-02 02:30 UTC; it must apply on 2026-12-01 ET
    join_ts = _naive_utc_from_et(2026, 12, 1, 9, 0)
    late_et_trade_ts = _naive_utc_from_et(2026, 12, 1, 21, 30)
    assert late_et_trade_ts.date() == date(2026, 12, 2)  # next day in UTC!

    user = SimpleNamespace(created_at=join_ts)
    tx = SimpleNamespace(
        id="tx1",
        symbol="AAPL",
        order_type="BUY",
        quantity=Decimal("10"),
        price_per_share=Decimal("100.00"),
        total_amount=Decimal("1000.00"),
        timestamp=late_et_trade_ts,
    )
    points = build_portfolio_history(
        user=user,
        transactions=[tx],
        close_prices_by_symbol={"AAPL": {date(2026, 12, 1): 102.0, date(2026, 12, 2): 105.0}},
        spy_closes={date(2026, 12, 1): 500.0, date(2026, 12, 2): 505.0},
    )
    assert [p.date for p in points] == ["2026-12-01", "2026-12-02"]
    assert points[0].cash == 9000.0
    assert points[0].invested_value == 1020.0
    assert points[0].portfolio_value == 10020.0


def test_stock_split_is_not_double_counted_with_raw_closes():
    # Buy 10 NVDA at $400 on Dec 1 ($6,000 cash + $4,000 stock).
    # 4-for-1 split on Dec 2 adds +30 shares (total 40) while RAW close moves $400 -> $100 -> $110.
    user = SimpleNamespace(created_at=_naive_utc_from_et(2026, 12, 1, 9, 35))
    txs = [
        SimpleNamespace(
            id="1",
            symbol="NVDA",
            order_type="BUY",
            quantity=Decimal("10"),
            price_per_share=Decimal("400.00"),
            total_amount=Decimal("4000.00"),
            timestamp=_naive_utc_from_et(2026, 12, 1, 10, 0),
        ),
        SimpleNamespace(
            id="2",
            symbol="NVDA",
            order_type="SPLIT",
            quantity=Decimal("30"),
            price_per_share=Decimal("0"),
            total_amount=Decimal("0.00"),
            timestamp=_naive_utc_from_et(2026, 12, 2, 0, 0),
        ),
    ]
    closes = {"NVDA": {date(2026, 12, 1): 400.0, date(2026, 12, 2): 100.0, date(2026, 12, 3): 110.0}}
    spy = {date(2026, 12, 1): 500.0, date(2026, 12, 2): 500.0, date(2026, 12, 3): 510.0}

    points = build_portfolio_history(user, txs, closes, spy)
    assert [p.portfolio_value for p in points] == [10000.0, 10000.0, 10400.0]
    assert all(p.cash == 6000.0 for p in points)
    assert points[2].benchmark_value == 10200.0


def test_pending_and_paid_dividends_keep_equity_continuous():
    # Buy 100 AAPL at $100 on Dec 1 ($0 cash, $10,000 stock).
    # Dec 2 is ex-dividend ($1/share = $100): AAPL drops to $99, pending_dividends = $100 -> equity stays $10,000.
    # Dec 3 is pay date: DIVIDEND tx adds $100 to cash, pending_dividends drops to $0 -> equity stays $10,000.
    user = SimpleNamespace(created_at=_naive_utc_from_et(2026, 12, 1, 9, 30))
    txs = [
        SimpleNamespace(
            id="1",
            symbol="AAPL",
            order_type="BUY",
            quantity=Decimal("100"),
            price_per_share=Decimal("100.00"),
            total_amount=Decimal("10000.00"),
            timestamp=_naive_utc_from_et(2026, 12, 1, 10, 0),
        ),
        SimpleNamespace(
            id="2",
            symbol="AAPL",
            order_type="DIVIDEND",
            quantity=Decimal("100"),
            price_per_share=Decimal("1.00"),
            total_amount=Decimal("100.00"),
            timestamp=_naive_utc_from_et(2026, 12, 3, 9, 0),
        ),
    ]
    entitlement = SimpleNamespace(
        ex_date=date(2026, 12, 2),
        payable_date=date(2026, 12, 3),
        amount=Decimal("100.00"),
        paid_at=_naive_utc_from_et(2026, 12, 3, 9, 0),
    )
    closes = {"AAPL": {date(2026, 12, 1): 100.0, date(2026, 12, 2): 99.0, date(2026, 12, 3): 99.0}}
    spy = {date(2026, 12, 1): 500.0, date(2026, 12, 2): 500.0, date(2026, 12, 3): 500.0}

    points = build_portfolio_history(user, txs, closes, spy, pending_dividend_rows=[entitlement])
    assert [(p.cash, p.pending_dividends, p.portfolio_value) for p in points] == [
        (0.0, 0.0, 10000.0),
        (0.0, 100.0, 10000.0),
        (100.0, 0.0, 10000.0),
    ]


def test_missing_historical_bars_forward_fill_never_zero():
    user = SimpleNamespace(created_at=_naive_utc_from_et(2026, 12, 1, 9, 30))
    tx = SimpleNamespace(
        id="1",
        symbol="NVDA",
        order_type="BUY",
        quantity=Decimal("1.32"),
        price_per_share=Decimal("150.00"),
        total_amount=Decimal("198.00"),
        timestamp=_naive_utc_from_et(2026, 12, 1, 10, 0),
    )
    # Day 1 has no NVDA bar at all (falls back to $150 trade price); Day 2 has $160; Day 3 missing (forward-fills $160)
    closes = {"NVDA": {date(2026, 12, 2): 160.0}}
    spy = {date(2026, 12, 1): 500.0, date(2026, 12, 2): 505.0, date(2026, 12, 3): 510.0}

    points = build_portfolio_history(user, txs := [tx], closes, spy)
    assert len(txs) == 1
    assert points[0].invested_value == round(1.32 * 150.0, 2)
    assert points[1].invested_value == round(1.32 * 160.0, 2)
    assert points[2].invested_value == round(1.32 * 160.0, 2)


def test_replay_reconciles_with_get_portfolio_after_splits_and_dividends(monkeypatch):
    headers = register_and_login("reconcile_user")
    use_market_prices(monkeypatch, {"NVDA": 160.0, "BAC": 50.0})
    buy(headers, "NVDA", "1.5")
    buy(headers, "BAC", "4")
    move_trades_to("reconcile_user", _naive_utc_from_et(2026, 12, 1, 11, 0))

    # Apply a 2-for-1 NVDA split on Dec 2 and an unpaid BAC dividend ($0.50/sh = $2.00) ex Dec 2, payable Dec 20
    use_corporate_actions(
        monkeypatch,
        alpaca_split("NVDA", 1, 2, "2026-12-02"),
        alpaca_dividend("BAC", "0.50", "2026-12-02", payable_date="2026-12-20"),
    )
    run_corporate_actions(date(2026, 12, 3))

    # Sell 1 post-split NVDA share on Dec 3 at $85
    use_market_prices(monkeypatch, {"NVDA": 85.0, "BAC": 52.0})
    sell(headers, "NVDA", "1")
    with SessionLocal() as db:
        user = db.query(models.User).filter(models.User.username == "reconcile_user").first()
        user.created_at = _naive_utc_from_et(2026, 12, 1, 9, 30)
        latest_sell = (
            db.query(models.Transaction)
            .filter(models.Transaction.user_id == user.id, models.Transaction.order_type == "SELL")
            .first()
        )
        latest_sell.timestamp = _naive_utc_from_et(2026, 12, 3, 14, 0)
        db.commit()
        txs = db.query(models.Transaction).filter(models.Transaction.user_id == user.id).all()
        divs = db.query(models.PendingDividend).filter(models.PendingDividend.user_id == user.id).all()
        db.expunge_all()

    # Value both /portfolio and build_portfolio_history at the exact same Dec 4 closing prices
    final_prices = {"NVDA": 90.0, "BAC": 51.0}
    use_market_prices(monkeypatch, final_prices)
    portfolio_json = client.get("/portfolio", headers=headers).json()

    points = build_portfolio_history(
        user=user,
        transactions=txs,
        close_prices_by_symbol={
            "NVDA": {
                date(2026, 12, 1): 160.0,
                date(2026, 12, 2): 80.0,
                date(2026, 12, 3): 85.0,
                date(2026, 12, 4): 90.0,
            },
            "BAC": {
                date(2026, 12, 1): 50.0,
                date(2026, 12, 2): 49.5,
                date(2026, 12, 3): 52.0,
                date(2026, 12, 4): 51.0,
            },
        },
        spy_closes={
            date(2026, 12, 1): 500.0,
            date(2026, 12, 2): 502.0,
            date(2026, 12, 3): 505.0,
            date(2026, 12, 4): 510.0,
        },
        pending_dividend_rows=divs,
    )
    final_pt = points[-1]
    assert final_pt.cash == portfolio_json["cash_balance"]
    assert final_pt.invested_value == portfolio_json["holdings_value"]
    assert final_pt.pending_dividends == portfolio_json["pending_dividends"]
    assert final_pt.portfolio_value == portfolio_json["total_equity"]


def test_history_endpoint_batches_single_alpaca_call_and_keeps_spy_anchor_across_ranges(monkeypatch):
    headers = register_and_login("range_anchor")
    today = market_data._latest_completed_trading_day(datetime.now(timezone.utc))
    join_day = today - timedelta(days=120)

    use_market_prices(monkeypatch, {"AAPL": 200.0})
    buy(headers, "AAPL", "10")
    with SessionLocal() as db:
        user = db.query(models.User).filter(models.User.username == "range_anchor").first()
        user.created_at = _naive_utc_from_et(join_day.year, join_day.month, join_day.day, 10, 0)
        db.query(models.Transaction).filter(models.Transaction.user_id == user.id).update(
            {"timestamp": _naive_utc_from_et(join_day.year, join_day.month, join_day.day, 11, 0)}
        )
        db.commit()

    trading_days = [join_day, today - timedelta(days=60), today - timedelta(days=20), today - timedelta(days=3), today]
    calls = []

    def fake_bars(req):
        calls.append(req)
        return {
            "AAPL": [_bar(d, 200.0 + i * 5) for i, d in enumerate(trading_days)],
            "SPY": [_bar(d, 500.0 * (1 + 0.02 * i)) for i, d in enumerate(trading_days)],
        }

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", fake_bars)

    resp_all = client.get("/portfolio/history?range=ALL", headers=headers).json()
    resp_1m = client.get("/portfolio/history?range=1M", headers=headers).json()
    resp_1w = client.get("/portfolio/history?range=1W", headers=headers).json()

    # Only ONE batched RAW Alpaca bars call for AAPL + SPY across all three range switches
    assert len(calls) == 1
    assert calls[0].adjustment == Adjustment.RAW
    assert set(calls[0].symbol_or_symbols) == {"AAPL", "SPY"}
    assert resp_all["cache_source"] == "alpaca"
    assert resp_1m["cache_source"] == "ram"
    assert resp_1w["cache_source"] == "ram"

    # Benchmark anchor stays locked to join_day across every range
    assert resp_all["benchmark_start_date"] == join_day.isoformat()
    assert resp_1m["benchmark_start_date"] == join_day.isoformat()
    assert resp_1w["benchmark_start_date"] == join_day.isoformat()
    assert resp_all["points"][-1]["benchmark_value"] == resp_1m["points"][-1]["benchmark_value"]
    assert resp_all["points"][-1]["benchmark_value"] == resp_1w["points"][-1]["benchmark_value"]
    assert len(resp_1w["points"]) < len(resp_all["points"])


def test_daily_pl_handles_overnight_holdings_intraday_buys_and_missing_feed(monkeypatch):
    # 1. Pure math check: 5 shares held overnight (prev_close=$100) + 10 bought today at $108, live price=$110
    # Overnight gain = 5 * (110 - 100) = +$50; intraday buy gain = 10 * (110 - 108) = +$20 -> total +$70.00
    today = date(2026, 12, 24)
    prev = date(2026, 12, 23)
    holdings = [SimpleNamespace(symbol="AAPL", quantity=Decimal("15"))]
    txs = [
        SimpleNamespace(
            symbol="AAPL",
            order_type="BUY",
            quantity=Decimal("10"),
            total_amount=Decimal("1080.00"),
            timestamp=_naive_utc_from_et(2026, 12, 24, 10, 30),
        )
    ]
    pl, pl_pct = calculate_daily_pl(
        holdings=holdings,
        live_prices={"AAPL": 110.0},
        transactions=txs,
        pending_dividend_rows=[],
        session_info={"current_session": today, "previous_session": prev, "closes": {"AAPL": 100.0}},
        total_equity=10070.0,
        today_et=today,
    )
    assert pl == 70.0
    assert pl_pct == round((70.0 / 10000.0) * 100, 2)

    # 2. Intraday buy at $110 when current price is still $110 -> $0.00 P/L (zero fake gain)
    pl_flat, _ = calculate_daily_pl(
        holdings=[SimpleNamespace(symbol="MSFT", quantity=Decimal("4"))],
        live_prices={"MSFT": 110.0},
        transactions=[
            SimpleNamespace(
                symbol="MSFT",
                order_type="BUY",
                quantity=Decimal("4"),
                total_amount=Decimal("440.00"),
                timestamp=_naive_utc_from_et(2026, 12, 24, 11, 0),
            )
        ],
        pending_dividend_rows=[],
        session_info={"current_session": today, "previous_session": prev, "closes": {}},
        total_equity=10000.0,
        today_et=today,
    )
    assert pl_flat == 0.0

    # 3. Missing previous close for an overnight holding -> (None, None), never fake $0 or 500
    pl_missing, pct_missing = calculate_daily_pl(
        holdings=[SimpleNamespace(symbol="AAPL", quantity=Decimal("5"))],
        live_prices={"AAPL": 110.0},
        transactions=[],
        pending_dividend_rows=[],
        session_info={"current_session": today, "previous_session": prev, "closes": {}},
        total_equity=10050.0,
        today_et=today,
    )
    assert (pl_missing, pct_missing) == (None, None)

    # 4. End-to-end GET /portfolio returns None gracefully when historical bars aren't available
    headers = register_and_login("pl_graceful")
    use_market_prices(monkeypatch, {"AAPL": 100.0})
    buy(headers, "AAPL", "2")
    move_trades_to("pl_graceful", _naive_utc_from_et(2026, 12, 10, 10, 0))
    resp = client.get("/portfolio", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["daily_pl"] is None
    assert resp.json()["daily_pl_pct"] is None
