from datetime import datetime, timezone
from types import SimpleNamespace

from helpers import client, register_and_login

import market_data


def use_live_prices(monkeypatch, last_trade, bid, ask):
    """Fakes AAPL's live IEX snapshot with a last trade and bid/ask quote."""
    now = market_data._quote_now_utc()
    market_data.clear_quote_caches()
    monkeypatch.setattr(
        market_data.stock_data_client,
        "get_stock_snapshot",
        lambda req: {
            "AAPL": SimpleNamespace(
                latest_trade=SimpleNamespace(price=last_trade, timestamp=now),
                latest_quote=SimpleNamespace(bid_price=bid, ask_price=ask, timestamp=now),
                daily_bar=None,
                previous_daily_bar=None,
            )
        },
    )


def get_quote(headers, symbol):
    return client.get(f"/market/quote/{symbol}", headers=headers)


def test_quote_requires_login():
    resp = client.get("/market/quote/AAPL")
    assert resp.status_code == 401


def test_quote_returns_bid_ask_and_last_trade(monkeypatch):
    use_live_prices(monkeypatch, last_trade=150.00, bid=149.95, ask=150.05)
    resp = get_quote(register_and_login("quinn"), "AAPL")
    assert resp.status_code == 200
    assert resp.json() == {
        "symbol": "AAPL",
        "name": "",  # no company name known in this test (see test_company_names.py)
        "bid": 149.95,
        "ask": 150.05,
        "last_price": 150.00,
        "spread": 0.10,
        "spread_bps": 6.67,
        "pricing_mode": "live_iex",
        "liquidity_tier": 1,
        "raw_iex_bid": 149.95,
        "raw_iex_ask": 150.05,
        "is_fillable": True,
        "unfillable_reason": None,
        "feed": "iex",
        "last_trade_price": 150.00,
        "bid_price": 149.95,
        "ask_price": 150.05,
    }


def test_quote_accepts_lowercase_symbol(monkeypatch):
    use_live_prices(monkeypatch, last_trade=150.00, bid=149.95, ask=150.05)
    resp = get_quote(register_and_login("rosa"), "aapl")
    assert resp.json()["symbol"] == "AAPL"


def test_quote_when_market_closed_shows_last_trade_only(monkeypatch):
    # Outside regular US trading hours (Wednesday 17:00 ET / 22:00 UTC)
    monkeypatch.setattr(
        market_data,
        "_quote_now_utc",
        lambda: datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc),
    )
    use_live_prices(monkeypatch, last_trade=150.00, bid=0.0, ask=0.0)
    resp = get_quote(register_and_login("sam"), "AAPL")
    body = resp.json()
    assert (body["bid_price"], body["ask_price"]) == (None, None)
    assert (body["bid"], body["ask"]) == (None, None)
    assert body["last_trade_price"] == 150.00
    assert body["is_fillable"] is False
    assert body["pricing_mode"] == "unfillable"


def test_quote_unknown_symbol_returns_400(monkeypatch):
    monkeypatch.setattr(market_data.stock_data_client, "get_stock_snapshot", lambda req: {})
    resp = get_quote(register_and_login("tara"), "ZZZZZ")
    assert resp.status_code == 400


def test_quote_rejects_malformed_symbol():
    resp = get_quote(register_and_login("uma"), "AAPL123")
    assert resp.status_code == 422
