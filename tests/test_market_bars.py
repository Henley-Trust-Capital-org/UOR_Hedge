"""Tests for GET /market/bars/{symbol} hybrid RAM + DB caching, feed fallback, and coalescing."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from alpaca.common.exceptions import APIError
from alpaca.data.enums import Adjustment, DataFeed
from helpers import client, register_and_login

import market_data
import models
from database import SessionLocal

ET = ZoneInfo("America/New_York")


def _bar(ts: datetime, close: float, volume: int):
    return SimpleNamespace(timestamp=ts, close=close, volume=volume)


def _et(year, month, day, hour, minute=0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ET).astimezone(timezone.utc)


def test_bars_requires_login():
    resp = client.get("/market/bars/NVDA")
    assert resp.status_code == 401


def test_bars_rejects_invalid_range_and_symbol():
    headers = register_and_login("bars_valid")
    assert client.get("/market/bars/NVDA?range=3M", headers=headers).status_code == 422
    assert client.get("/market/bars/NVDA?range=ALL", headers=headers).status_code == 422
    assert client.get("/market/bars/NVDA123?range=1D", headers=headers).status_code == 422


def test_1d_filters_regular_hours_latest_session_caches_in_ram_and_stitches_live_trade(monkeypatch):
    headers = register_and_login("bars_1d")
    calls = []

    def fake_get_bars(req):
        calls.append(req)
        return {
            "NVDA": [
                # Previous trading day (should be excluded from 1D)
                _bar(_et(2026, 12, 23, 15, 55), 138.00, 50000),
                # Latest session: pre-market (excluded), regular hours (kept), after-hours (excluded)
                _bar(_et(2026, 12, 24, 8, 30), 139.00, 10000),
                _bar(_et(2026, 12, 24, 10, 0), 141.50, 80000),  # unsorted on purpose
                _bar(_et(2026, 12, 24, 9, 30), 140.00, 120000),
                _bar(_et(2026, 12, 24, 9, 30), 140.25, 125000),  # duplicate timestamp
                _bar(_et(2026, 12, 24, 17, 15), 145.00, 5000),
            ]
        }

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", fake_get_bars)

    resp1 = client.get("/market/bars/nvda?range=1D", headers=headers)
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["symbol"] == "NVDA"
    assert body1["range"] == "1D"
    assert body1["feed"] == "iex"
    assert body1["cache_source"] == "alpaca"
    assert body1["is_stale"] is False
    assert body1["volume_note"] == "IEX venue volume only"
    assert len(body1["bars"]) == 2
    assert body1["bars"][0]["time"] < body1["bars"][1]["time"]
    assert body1["bars"][0]["close"] == 140.25
    assert body1["bars"][1]["close"] == 141.50

    assert len(calls) == 1
    assert calls[0].adjustment == Adjustment.SPLIT
    assert calls[0].limit == 1000
    assert calls[0].feed == DataFeed.IEX

    # Populate latest trade cache (as GET /market/quote would) without calling Alpaca bars again
    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_latest_trade",
        lambda req: {"NVDA": SimpleNamespace(price=142.10, timestamp=_et(2026, 12, 24, 10, 4))},
    )
    assert market_data.get_latest_price("NVDA") == 142.10

    resp2 = client.get("/market/bars/NVDA?range=1D", headers=headers)
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["cache_source"] == "ram"
    assert len(calls) == 1  # zero extra Alpaca bar calls
    assert len(body2["bars"]) == 3
    assert body2["bars"][-1]["close"] == 142.10
    assert body2["bars"][-1]["volume"] == 0


def test_1w_keeps_latest_5_regular_sessions_and_caches(monkeypatch):
    headers = register_and_login("bars_1w")
    calls = []
    # 6 distinct weekdays; only the latest 5 should remain
    days = [(2026, 12, 16), (2026, 12, 17), (2026, 12, 18), (2026, 12, 21), (2026, 12, 22), (2026, 12, 23)]

    def fake_get_bars(req):
        calls.append(req)
        return {
            "AAPL": [
                _bar(_et(y, m, d, 10, 0), 200.0 + idx, 10000 + idx)
                for idx, (y, m, d) in enumerate(days)
            ]
        }

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", fake_get_bars)

    resp1 = client.get("/market/bars/AAPL?range=1W", headers=headers)
    assert resp1.status_code == 200
    assert len(resp1.json()["bars"]) == 5
    assert resp1.json()["bars"][0]["close"] == 201.0

    resp2 = client.get("/market/bars/AAPL?range=1W", headers=headers)
    assert resp2.json()["cache_source"] == "ram"
    assert len(calls) == 1


def test_daily_cold_miss_persists_to_db_and_slices_1m_1y_5y_without_extra_calls(monkeypatch):
    headers = register_and_login("bars_daily")
    calls = []
    today = market_data._latest_completed_trading_day(datetime.now(timezone.utc))
    sample_dates = [
        today - timedelta(days=1200),
        today - timedelta(days=400),
        today - timedelta(days=100),
        today - timedelta(days=10),
        today,
    ]

    def fake_get_bars(req):
        calls.append(req)
        return {
            "MSFT": [
                _bar(datetime(d.year, d.month, d.day, 20, 0, tzinfo=timezone.utc), 300.0 + i, 500000 + i)
                for i, d in enumerate(sample_dates)
            ]
        }

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", fake_get_bars)

    # Cold miss on 1M fetches 5Y with limit=2000 and SIP feed
    resp_1m = client.get("/market/bars/MSFT?range=1M", headers=headers)
    assert resp_1m.status_code == 200
    body_1m = resp_1m.json()
    assert body_1m["cache_source"] == "alpaca"
    assert body_1m["feed"] == "sip"
    assert body_1m["volume_note"] == "Consolidated US market volume"
    assert len(body_1m["bars"]) == 2  # today-10 and today
    assert len(calls) == 1
    assert calls[0].limit == 2000
    assert calls[0].adjustment == Adjustment.SPLIT
    assert calls[0].feed == DataFeed.SIP

    # 1Y and 5Y served straight from RAM hot cache (0 Alpaca calls)
    resp_1y = client.get("/market/bars/MSFT?range=1Y", headers=headers)
    assert resp_1y.json()["cache_source"] == "ram"
    assert len(resp_1y.json()["bars"]) == 3

    resp_5y = client.get("/market/bars/MSFT?range=5Y", headers=headers)
    assert resp_5y.json()["cache_source"] == "ram"
    assert len(resp_5y.json()["bars"]) == 5
    assert len(calls) == 1

    # Simulate RAM eviction: DB rows are already up-to-date -> 0 Alpaca calls, cache_source == "db"
    market_data.clear_bars_caches()
    resp_db = client.get("/market/bars/MSFT?range=5Y", headers=headers)
    assert resp_db.status_code == 200
    assert resp_db.json()["cache_source"] == "db"
    assert len(resp_db.json()["bars"]) == 5
    assert len(calls) == 1


def test_daily_incremental_append_fetches_only_gap_and_dedupes(monkeypatch):
    headers = register_and_login("bars_inc")
    today = market_data._latest_completed_trading_day(datetime.now(timezone.utc))
    old_day = today - timedelta(days=7)

    with SessionLocal() as db:
        db.add(models.DailyBar(symbol="GOOG", bar_date=old_day, close=Decimal("180.0000"), volume=900000))
        db.commit()

    calls = []

    def fake_get_bars(req):
        calls.append(req)
        return {
            "GOOG": [
                _bar(datetime(today.year, today.month, today.day, 20, 0, tzinfo=timezone.utc), 185.25, 1100000),
            ]
        }

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", fake_get_bars)

    resp = client.get("/market/bars/GOOG?range=1M", headers=headers)
    assert resp.status_code == 200
    assert len(calls) == 1
    assert calls[0].limit == 1000
    assert calls[0].start.date() == old_day + timedelta(days=1)
    assert [bar["time"] for bar in resp.json()["bars"]] == [old_day.isoformat(), today.isoformat()]

    with SessionLocal() as db:
        assert db.query(models.DailyBar).filter(models.DailyBar.symbol == "GOOG").count() == 2


def test_sip_rejection_falls_back_to_iex(monkeypatch):
    headers = register_and_login("bars_fallback")
    feeds_tried = []
    today = market_data._latest_completed_trading_day(datetime.now(timezone.utc))

    def fake_get_bars(req):
        feeds_tried.append(req.feed)
        if req.feed == DataFeed.SIP:
            raise APIError('{"message": "subscription does not permit querying recent SIP data"}')
        return {
            "TSLA": [
                _bar(datetime(today.year, today.month, today.day, 20, 0, tzinfo=timezone.utc), 250.0, 2000000),
            ]
        }

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", fake_get_bars)

    resp = client.get("/market/bars/TSLA?range=1Y", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert feeds_tried == [DataFeed.SIP, DataFeed.IEX]
    assert body["feed"] == "iex"
    assert body["volume_note"] == "IEX venue volume only"
    assert len(body["bars"]) == 1


def test_stale_fallback_when_alpaca_rate_limits(monkeypatch):
    headers = register_and_login("bars_stale")
    today = market_data._latest_completed_trading_day(datetime.now(timezone.utc))
    old_day = today - timedelta(days=10)

    # 1. Daily stale fallback from DB when incremental append hits 429/APIError
    with SessionLocal() as db:
        db.add(models.DailyBar(symbol="AMD", bar_date=old_day, close=Decimal("130.0000"), volume=700000))
        db.commit()

    def always_fail(req):
        raise APIError('{"message": "too many requests"}')

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", always_fail)
    resp_daily = client.get("/market/bars/AMD?range=1M", headers=headers)
    assert resp_daily.status_code == 200
    assert resp_daily.json()["is_stale"] is True
    assert resp_daily.json()["cache_source"] == "db"
    assert len(resp_daily.json()["bars"]) == 1

    # 2. Intraday stale fallback after TTL cache expires
    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_bars",
        lambda req: {"AMD": [_bar(_et(2026, 12, 24, 10, 0), 131.0, 50000)]},
    )
    assert client.get("/market/bars/AMD?range=1D", headers=headers).status_code == 200
    # Expire live TTL entry while keeping _intraday_stale_cache
    market_data.intraday_1d_cache.clear()
    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", always_fail)

    resp_1d_stale = client.get("/market/bars/AMD?range=1D", headers=headers)
    assert resp_1d_stale.status_code == 200
    assert resp_1d_stale.json()["is_stale"] is True
    assert resp_1d_stale.json()["bars"][0]["close"] == 131.0


def test_request_coalescing_runs_single_alpaca_call_under_concurrency(monkeypatch):
    call_count = 0
    count_lock = threading.Lock()

    def slow_get_bars(req):
        nonlocal call_count
        time.sleep(0.05)
        with count_lock:
            call_count += 1
        return {"NVDA": [_bar(_et(2026, 12, 24, 10, 0), 141.0, 90000)]}

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_bars", slow_get_bars)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: market_data.get_historical_bars("NVDA", "1D"), range(8)))

    assert call_count == 1
    assert all(r["bars"][0]["close"] == 141.0 for r in results)


def test_refresh_symbol_daily_bars_replaces_existing_rows(monkeypatch):
    today = market_data._latest_completed_trading_day(datetime.now(timezone.utc))
    with SessionLocal() as db:
        db.add(models.DailyBar(symbol="NVDA", bar_date=today, close=Decimal("1200.0000"), volume=100000))
        db.commit()

    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_bars",
        lambda req: {
            "NVDA": [
                _bar(datetime(today.year, today.month, today.day, 20, 0, tzinfo=timezone.utc), 120.0, 1000000),
            ]
        },
    )

    refreshed = market_data.refresh_symbol_daily_bars("NVDA")
    assert refreshed == [(today, 120.0, 1000000)]
    with SessionLocal() as db:
        rows = db.query(models.DailyBar).filter(models.DailyBar.symbol == "NVDA").all()
        assert len(rows) == 1
        assert float(rows[0].close) == 120.0
        assert rows[0].volume == 1000000
