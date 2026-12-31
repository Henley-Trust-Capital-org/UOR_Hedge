"""Integration tests for 1:1 display-vs-execution parity, IEX-only anti-exploit rules, and tier caching."""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from alpaca.data.enums import DataFeed
from helpers import client, get_cash_balance, register_and_login

import market_data
import models
from database import SessionLocal


def test_display_and_execution_parity_on_clamped_iex_quote_and_shared_ttl_cache(monkeypatch):
    now = market_data._quote_now_utc()
    snapshot_calls = []

    def fake_nvda_snapshot(req):
        snapshot_calls.append(req)
        return {
            "NVDA": SimpleNamespace(
                latest_trade=SimpleNamespace(price=140.03, timestamp=now),
                latest_quote=SimpleNamespace(bid_price=139.20, ask_price=141.10, timestamp=now),
                daily_bar=SimpleNamespace(close=140.03, volume=1_500_000),
                previous_daily_bar=SimpleNamespace(close=138.50, volume=2_000_000),
            )
        }

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_snapshot", fake_nvda_snapshot)
    headers = register_and_login("parity_trader")

    # 1. Quote endpoint returns clamped Tier 1 quote and transparent raw IEX metadata
    quote_resp = client.get("/market/quote/NVDA", headers=headers)
    assert quote_resp.status_code == 200
    quote = quote_resp.json()
    assert quote["symbol"] == "NVDA"
    assert quote["bid"] == 140.00
    assert quote["ask"] == 140.06
    assert quote["last_price"] == 140.03
    assert quote["spread"] == 0.06
    assert quote["spread_bps"] == 4.28
    assert quote["pricing_mode"] == "synthetic_clamped"
    assert quote["liquidity_tier"] == 1
    assert quote["raw_iex_bid"] == 139.20
    assert quote["raw_iex_ask"] == 141.10
    assert quote["is_fillable"] is True
    assert quote["unfillable_reason"] is None
    assert quote["feed"] == "iex"

    # 2. Immediate BUY executes at exact displayed ask ($140.06) using shared 10s cache (0 extra Alpaca calls)
    # Also verify client-injected price fields are ignored server-side.
    buy_resp = client.post(
        "/trade/buy",
        json={"symbol": "NVDA", "quantity": 10, "price": 1.00, "ask": 1.00},
        headers=headers,
    )
    assert buy_resp.status_code == 200
    buy_body = buy_resp.json()
    assert buy_body["price_per_share"] == 140.06
    assert buy_body["total_cost"] == 1400.60
    assert get_cash_balance("parity_trader") == Decimal("8599.40")

    # 3. Immediate SELL executes at exact displayed bid ($140.00)
    sell_resp = client.post(
        "/trade/sell",
        json={"symbol": "NVDA", "quantity": 10, "price": 999.00, "bid": 999.00},
        headers=headers,
    )
    assert sell_resp.status_code == 200
    sell_body = sell_resp.json()
    assert sell_body["price_per_share"] == 140.00
    assert sell_body["total_cost"] == 1400.00
    assert get_cash_balance("parity_trader") == Decimal("9999.40")  # exact 10 * $0.06 round-trip spread

    # Quote + buy + sell all coalesced into 1 IEX snapshot request
    assert len(snapshot_calls) == 1
    assert snapshot_calls[0].feed == DataFeed.IEX


def test_live_quotes_and_trades_never_use_sip_even_if_env_configured_to_sip(monkeypatch):
    monkeypatch.setattr(market_data, "ALPACA_DATA_FEED", "sip")
    now = market_data._quote_now_utc()
    seen_snapshot_feeds = []
    seen_trade_feeds = []

    def fake_snapshot(req):
        seen_snapshot_feeds.append(req.feed)
        return {
            "AAPL": SimpleNamespace(
                latest_trade=SimpleNamespace(price=200.00, timestamp=now),
                latest_quote=SimpleNamespace(bid_price=199.98, ask_price=200.02, timestamp=now),
                daily_bar=None,
                previous_daily_bar=None,
            )
        }

    def fake_latest_trade(req):
        seen_trade_feeds.append(req.feed)
        return {"AAPL": SimpleNamespace(price=200.00, timestamp=now)}

    monkeypatch.setattr(market_data.stock_data_client, "get_stock_snapshot", fake_snapshot)
    monkeypatch.setattr(market_data.stock_data_client, "get_stock_latest_trade", fake_latest_trade)

    headers = register_and_login("anti_sip")
    q_resp = client.get("/market/quote/AAPL", headers=headers)
    assert q_resp.status_code == 200
    assert q_resp.json()["feed"] == "iex"

    assert market_data.get_latest_price("AAPL") == 200.00
    assert market_data.get_latest_prices(["AAPL"]) == {"AAPL": 200.00}

    assert seen_snapshot_feeds == [DataFeed.IEX]
    assert seen_trade_feeds == [DataFeed.IEX, DataFeed.IEX]


def test_unfillable_quote_rejects_buy_and_sell_orders_with_clear_400(monkeypatch):
    now = market_data._quote_now_utc()
    headers = register_and_login("unfillable_user")

    # Seed 2 shares while quote is valid
    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_snapshot",
        lambda req: {
            "SMCAP": SimpleNamespace(
                latest_trade=SimpleNamespace(price=25.00, timestamp=now),
                latest_quote=SimpleNamespace(bid_price=24.99, ask_price=25.01, timestamp=now),
                daily_bar=None,
                previous_daily_bar=None,
            )
        },
    )
    assert client.post("/trade/buy", json={"symbol": "SMCAP", "quantity": 2}, headers=headers).status_code == 200

    # Now simulate broken wide quote + stale IEX trade during active market hours
    market_data.clear_quote_caches()
    stale_ts = now - timedelta(minutes=45)
    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_snapshot",
        lambda req: {
            "SMCAP": SimpleNamespace(
                latest_trade=SimpleNamespace(price=25.00, timestamp=stale_ts),
                latest_quote=SimpleNamespace(bid_price=20.00, ask_price=30.00, timestamp=stale_ts),
                daily_bar=None,
                previous_daily_bar=None,
            )
        },
    )

    q_resp = client.get("/market/quote/SMCAP", headers=headers)
    assert q_resp.status_code == 200
    assert q_resp.json()["is_fillable"] is False
    assert "stale" in q_resp.json()["unfillable_reason"].lower()

    buy_resp = client.post("/trade/buy", json={"symbol": "SMCAP", "quantity": 1}, headers=headers)
    assert buy_resp.status_code == 400
    assert "stale" in buy_resp.json()["detail"].lower()

    sell_resp = client.post("/trade/sell", json={"symbol": "SMCAP", "quantity": 1}, headers=headers)
    assert sell_resp.status_code == 400
    assert "stale" in sell_resp.json()["detail"].lower()


def test_liquidity_tier_reuses_stored_daily_bars_with_zero_extra_api_calls(monkeypatch):
    now = market_data._quote_now_utc()
    # Insert stored SIP daily bar with $120M dollar volume ($100 * 1,200,000) -> Tier 2 (+/- 7.5 bps)
    with SessionLocal() as db:
        db.add(
            models.DailyBar(
                symbol="RBLX",
                bar_date=date(2026, 12, 29),
                close=Decimal("100.0000"),
                volume=1_200_000,
            )
        )
        db.commit()

    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_snapshot",
        lambda req: {
            "RBLX": SimpleNamespace(
                latest_trade=SimpleNamespace(price=100.00, timestamp=now),
                latest_quote=SimpleNamespace(bid_price=98.00, ask_price=102.00, timestamp=now),
                # Low IEX-only venue volume on snapshot would look like Tier 3 ($2M),
                # but cached DailyBar ADV upgrades it to Tier 2 ($120M) with 0 extra Alpaca calls.
                daily_bar=SimpleNamespace(close=100.00, volume=10_000),
                previous_daily_bar=SimpleNamespace(close=100.00, volume=20_000),
            )
        },
    )

    headers = register_and_login("tier2_user")
    resp = client.get("/market/quote/RBLX", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["liquidity_tier"] == 2
    assert body["pricing_mode"] == "synthetic_clamped"
    assert body["bid"] == 99.92
    assert body["ask"] == 100.08
