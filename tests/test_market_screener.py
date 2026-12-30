"""Tests for GET /market/screener Alpaca Screener integration, batched snapshots, caching, and error handling."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from alpaca.common.exceptions import APIError
from alpaca.data.enums import MarketType, MostActivesBy
from helpers import client, register_and_login, use_stock_list

import market_data


def _fake_snapshot(price=141.03, prev_close=137.91, volume=48210500, trade_count=312400):
    return SimpleNamespace(
        latest_trade=SimpleNamespace(price=price) if price is not None else None,
        daily_bar=SimpleNamespace(close=price, volume=volume, trade_count=trade_count)
        if any(v is not None for v in (price, volume, trade_count))
        else None,
        previous_daily_bar=SimpleNamespace(close=prev_close) if prev_close is not None else None,
    )


def _fake_actives_resp(rows, last_updated=None):
    return SimpleNamespace(
        most_actives=rows,
        last_updated=last_updated or datetime(2026, 12, 30, 15, 20, 0, tzinfo=timezone.utc),
    )


def _fake_movers_resp(gainers, losers, last_updated=None):
    return SimpleNamespace(
        gainers=gainers,
        losers=losers,
        market_type=MarketType.STOCKS,
        last_updated=last_updated or datetime(2026, 12, 30, 15, 20, 0, tzinfo=timezone.utc),
    )


@pytest.fixture(autouse=True)
def default_screener_assets(monkeypatch):
    use_stock_list(
        monkeypatch,
        [
            ("NVDA", "NVIDIA Corporation"),
            ("AAPL", "Apple Inc."),
            ("PENNY", "Penny Corp"),
            ("SPACW", "Example Warrant"),
            ("GAIN", "Big Gainer Inc."),
            ("LOSE", "Big Loser Corp."),
        ],
    )


def test_screener_requires_login_and_validates_params():
    assert client.get("/market/screener").status_code == 401
    headers = register_and_login("screener_valid")
    assert client.get("/market/screener?view=invalid", headers=headers).status_code == 422
    assert client.get("/market/screener?by=invalid", headers=headers).status_code == 422
    assert client.get("/market/screener?top=0", headers=headers).status_code == 422
    assert client.get("/market/screener?top=51", headers=headers).status_code == 422


def test_most_actives_enriches_with_single_batched_snapshot_and_shares_cache(monkeypatch):
    alice = register_and_login("scr_alice")
    bob = register_and_login("scr_bob")
    actives_calls = []
    snapshot_calls = []

    def fake_actives(req):
        actives_calls.append(req)
        return _fake_actives_resp([
            SimpleNamespace(symbol="NVDA", volume=48210500, trade_count=312400),
            SimpleNamespace(symbol="PENNY", volume=25000000, trade_count=90000),
            SimpleNamespace(symbol="SPACW", volume=12000000, trade_count=15000),
            SimpleNamespace(symbol="UNLIST", volume=8000000, trade_count=5000),
        ])

    def fake_snapshot(req):
        snapshot_calls.append(req)
        return {
            "NVDA": _fake_snapshot(price=141.03, prev_close=137.91),
            "PENNY": _fake_snapshot(price=0.45, prev_close=0.50),
            "SPACW": _fake_snapshot(price=2.50, prev_close=2.00),
        }

    monkeypatch.setattr(market_data.screener_client, "get_most_actives", fake_actives)
    monkeypatch.setattr(market_data.stock_data_client, "get_stock_snapshot", fake_snapshot)

    r1 = client.get("/market/screener?view=actives&by=volume&top=25", headers=alice)
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["view"] == "actives"
    assert body1["by"] == "volume"
    assert body1["cache_source"] == "alpaca"
    assert body1["is_stale"] is False
    assert body1["last_updated"] == "2026-12-30T15:20:00Z"
    assert len(actives_calls) == 1
    assert actives_calls[0].by == MostActivesBy.VOLUME
    assert actives_calls[0].top == 25
    assert len(snapshot_calls) == 1
    assert snapshot_calls[0].symbol_or_symbols == ["NVDA", "PENNY", "SPACW", "UNLIST"]

    items = body1["items"]
    assert items[0]["rank"] == 1
    assert items[0]["symbol"] == "NVDA"
    assert items[0]["company_name"] == "NVIDIA Corporation"
    assert items[0]["price"] == 141.03
    assert items[0]["change"] == 3.12
    assert items[0]["percent_change"] == 2.26
    assert items[0]["volume"] == 48210500
    assert items[0]["trade_count"] == 312400
    assert items[0]["is_us_listed"] is True
    assert items[0]["is_tradable"] is True
    assert items[0]["is_low_price_or_warrant"] is False

    # Penny stock (< $1.00) and warrant (>4 chars ending in W) are flagged, not dropped
    assert items[1]["is_low_price_or_warrant"] is True
    assert items[2]["is_low_price_or_warrant"] is True

    # Non-US-listed ticker with missing snapshot degrades cleanly
    assert items[3]["symbol"] == "UNLIST"
    assert items[3]["is_us_listed"] is False
    assert items[3]["is_tradable"] is False
    assert items[3]["company_name"] is None
    assert items[3]["price"] is None

    # Second member hits shared RAM cache with 0 extra Alpaca calls
    r2 = client.get("/market/screener?view=actives&by=volume&top=25", headers=bob)
    assert r2.status_code == 200
    assert r2.json()["cache_source"] == "ram"
    assert len(actives_calls) == 1
    assert len(snapshot_calls) == 1


def test_movers_caches_gainers_and_losers_together_with_zero_extra_calls(monkeypatch):
    headers = register_and_login("scr_movers")
    movers_calls = []
    snapshot_calls = []

    def fake_movers(req):
        movers_calls.append(req)
        return _fake_movers_resp(
            gainers=[SimpleNamespace(symbol="GAIN", price=55.0, change=10.0, percent_change=22.22)],
            losers=[SimpleNamespace(symbol="LOSE", price=12.0, change=-3.0, percent_change=-20.0)],
        )

    def fake_snapshot(req):
        snapshot_calls.append(req)
        return {
            "GAIN": _fake_snapshot(price=55.0, prev_close=45.0, volume=9100000, trade_count=42000),
            "LOSE": _fake_snapshot(price=12.0, prev_close=15.0, volume=6300000, trade_count=31000),
        }

    monkeypatch.setattr(market_data.screener_client, "get_market_movers", fake_movers)
    monkeypatch.setattr(market_data.stock_data_client, "get_stock_snapshot", fake_snapshot)

    g_resp = client.get("/market/screener?view=gainers&top=25", headers=headers)
    assert g_resp.status_code == 200
    g_body = g_resp.json()
    assert g_body["view"] == "gainers"
    assert g_body["by"] is None
    assert g_body["cache_source"] == "alpaca"
    assert g_body["items"][0]["symbol"] == "GAIN"
    assert g_body["items"][0]["volume"] == 9100000
    assert g_body["items"][0]["trade_count"] == 42000
    assert len(movers_calls) == 1
    assert movers_calls[0].market_type == MarketType.STOCKS
    assert len(snapshot_calls) == 1

    # Switching to losers must reuse the cached movers payload with 0 extra Alpaca calls
    l_resp = client.get("/market/screener?view=losers&top=25", headers=headers)
    assert l_resp.status_code == 200
    l_body = l_resp.json()
    assert l_body["view"] == "losers"
    assert l_body["cache_source"] == "ram"
    assert l_body["items"][0]["symbol"] == "LOSE"
    assert l_body["items"][0]["percent_change"] == -20.0
    assert l_body["items"][0]["volume"] == 6300000
    assert len(movers_calls) == 1
    assert len(snapshot_calls) == 1


def test_snapshot_failure_degrades_gracefully_without_failing_screener(monkeypatch):
    headers = register_and_login("scr_snap_fail")
    monkeypatch.setattr(
        market_data.screener_client,
        "get_most_actives",
        lambda req: _fake_actives_resp([SimpleNamespace(symbol="NVDA", volume=1000, trade_count=50)]),
    )
    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_snapshot",
        lambda req: (_ for _ in ()).throw(APIError('{"message": "snapshot unavailable"}')),
    )

    resp = client.get("/market/screener?view=actives&by=trades", headers=headers)
    assert resp.status_code == 200
    item = resp.json()["items"][0]
    assert item["symbol"] == "NVDA"
    assert item["volume"] == 1000
    assert item["trade_count"] == 50
    assert item["price"] is None
    assert item["change"] is None
    assert item["percent_change"] is None


def test_screener_403_plan_restriction_returns_clean_403(monkeypatch):
    headers = register_and_login("scr_403")
    http_err = SimpleNamespace(response=SimpleNamespace(status_code=403))
    err_403 = APIError('{"message": "subscription does not permit screener"}', http_error=http_err)

    monkeypatch.setattr(
        market_data.screener_client,
        "get_most_actives",
        lambda req: (_ for _ in ()).throw(err_403),
    )

    resp = client.get("/market/screener?view=actives", headers=headers)
    assert resp.status_code == 403
    assert "subscription" in resp.json()["detail"].lower()


def test_screener_stale_fallback_on_429_and_inflight_coalescing(monkeypatch):
    headers = register_and_login("scr_stale")
    call_count = 0
    lock = threading.Lock()

    def slow_actives(req):
        nonlocal call_count
        time.sleep(0.05)
        with lock:
            call_count += 1
        return _fake_actives_resp([SimpleNamespace(symbol="NVDA", volume=5000, trade_count=200)])

    monkeypatch.setattr(market_data.screener_client, "get_most_actives", slow_actives)
    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_snapshot",
        lambda req: {"NVDA": _fake_snapshot(price=140.0, prev_close=135.0)},
    )

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: market_data.get_market_screener(view="actives", by="volume", top=25), range(6)))

    assert call_count == 1
    assert all(r["items"][0]["symbol"] == "NVDA" for r in results)

    # Expire TTL cache and simulate Alpaca 429 -> serves stale fallback with is_stale=True
    market_data.screener_cache.clear()
    monkeypatch.setattr(
        market_data.screener_client,
        "get_most_actives",
        lambda req: (_ for _ in ()).throw(APIError('{"message": "too many requests"}')),
    )

    stale_resp = client.get("/market/screener?view=actives&by=volume&top=25", headers=headers)
    assert stale_resp.status_code == 200
    assert stale_resp.json()["is_stale"] is True
    assert stale_resp.json()["cache_source"] == "ram"
    assert stale_resp.json()["items"][0]["symbol"] == "NVDA"
