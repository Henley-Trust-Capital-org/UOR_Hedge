"""Tests for GET /market/news Alpaca News integration, shared TTL cache, sanitization, and holdings scope."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from alpaca.common.exceptions import APIError
from helpers import buy, client, register_and_login, use_market_prices, use_stock_list

import market_data
import models
from database import SessionLocal


def _fake_article(
    article_id=42198301,
    headline="<b>NVIDIA</b> &amp; Partners Expand &lt;i&gt;Data Centers&lt;/i&gt;",
    summary="<p>Plain-text &quot;sanitized&quot; summary with <a href='x'>link</a>.</p>",
    source="benzinga",
    author="Jane Doe",
    url="https://example.com/nvda-news",
    images=None,
    symbols=None,
    created_at=None,
):
    return SimpleNamespace(
        id=article_id,
        headline=headline,
        summary=summary,
        source=source,
        author=author,
        url=url,
        images=images if images is not None else [
            SimpleNamespace(size=SimpleNamespace(value="large"), url="https://img.example.com/large.jpg"),
            SimpleNamespace(size=SimpleNamespace(value="thumb"), url="https://img.example.com/thumb.jpg"),
            SimpleNamespace(size=SimpleNamespace(value="small"), url="https://img.example.com/small.jpg"),
        ],
        symbols=symbols if symbols is not None else ["nvda", "MSFT", "NVDA"],
        created_at=created_at or datetime(2026, 12, 29, 15, 12, 0, tzinfo=timezone.utc),
    )


def _news_set(*articles):
    # Matches alpaca-py NewsSet structure: news_set.data["news"]
    return SimpleNamespace(data={"news": list(articles)}, next_page_token=None)


@pytest.fixture(autouse=True)
def default_us_asset_list(monkeypatch):
    """Default active US-listed Alpaca tickers for news tests (non-US tickers like TYRES/FSECURE/BNP/MFI omitted)."""
    use_stock_list(
        monkeypatch,
        [
            ("AAPL", "Apple Inc."),
            ("BAC", "Bank of America Corporation"),
            ("C", "Citigroup Inc."),
            ("GOOG", "Alphabet Inc."),
            ("LLY", "Eli Lilly and Company"),
            ("LMT", "Lockheed Martin Corporation"),
            ("MRK", "Merck & Co., Inc."),
            ("MSFT", "Microsoft Corporation"),
            ("NVDA", "NVIDIA Corporation"),
            ("RIVN", "Rivian Automotive, Inc."),
            ("SBUX", "Starbucks Corporation"),
            ("SPCX", "The SPAC and New Issue ETF"),
        ],
    )


def test_news_requires_login_and_validates_params():
    assert client.get("/market/news").status_code == 401
    headers = register_and_login("news_valid")
    assert client.get("/market/news?scope=invalid", headers=headers).status_code == 422
    assert client.get("/market/news?limit=0", headers=headers).status_code == 422
    assert client.get("/market/news?limit=51", headers=headers).status_code == 422
    assert client.get("/market/news?symbol=NVDA123", headers=headers).status_code == 422


def test_general_news_follows_alpaca_free_tier_rules_sanitizes_and_shares_cache(monkeypatch):
    alice = register_and_login("news_alice")
    bob = register_and_login("news_bob")
    requests_seen = []

    def fake_get_news(req):
        requests_seen.append(req)
        return _news_set(_fake_article())

    monkeypatch.setattr(market_data.news_client, "get_news", fake_get_news)

    resp1 = client.get("/market/news", headers=alice)
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["scope"] == "all"
    assert body1["applied_symbols"] == []
    assert body1["cache_source"] == "alpaca"
    assert body1["is_stale"] is False

    # Strict Alpaca request rules: no start/end, no symbols for general news, include_content=False, sort="desc"
    assert len(requests_seen) == 1
    req = requests_seen[0]
    assert req.symbols is None
    assert req.start is None
    assert req.end is None
    assert req.include_content is False
    assert str(getattr(req.sort, "value", req.sort)).lower() == "desc"
    assert req.limit == 25

    # HTML stripped/unescaped, thumb preferred over small/large, symbols deduped uppercase, ISO UTC Z timestamp
    art = body1["articles"][0]
    assert art["headline"] == "NVIDIA & Partners Expand Data Centers"
    assert art["summary"] == 'Plain-text "sanitized" summary with link .'
    assert art["image_url"] == "https://img.example.com/thumb.jpg"
    assert art["symbols"] == ["NVDA", "MSFT"]
    assert art["created_at"] == "2026-12-29T15:12:00Z"

    # Second member shares the exact same cached feed with 0 extra Alpaca calls
    resp2 = client.get("/market/news", headers=bob)
    assert resp2.status_code == 200
    assert resp2.json()["cache_source"] == "ram"
    assert len(requests_seen) == 1


def test_holdings_news_empty_portfolio_makes_zero_alpaca_calls():
    # conftest blocks real Alpaca get_news with AssertionError; 0 holdings must return immediately without calling it
    headers = register_and_login("news_empty")
    resp = client.get("/market/news?scope=holdings", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["scope"] == "holdings"
    assert body["applied_symbols"] == []
    assert body["cache_source"] == "none"
    assert body["articles"] == []


def test_holdings_news_passes_sorted_csv_string_and_shares_canonical_cache(monkeypatch):
    alice = register_and_login("hold_alice")
    bob = register_and_login("hold_bob")
    use_market_prices(monkeypatch, {"NVDA": 140.0, "BAC": 45.0})

    # Alice buys NVDA then BAC; Bob buys BAC then NVDA
    buy(alice, "NVDA", "2")
    buy(alice, "BAC", "3")
    buy(bob, "BAC", "5")
    buy(bob, "NVDA", "1")

    requests_seen = []

    def fake_get_news(req):
        requests_seen.append(req)
        return _news_set(_fake_article(symbols=["BAC", "NVDA"]))

    monkeypatch.setattr(market_data.news_client, "get_news", fake_get_news)

    r_alice = client.get("/market/news?scope=holdings", headers=alice).json()
    r_bob = client.get("/market/news?scope=holdings", headers=bob).json()

    assert len(requests_seen) == 1
    assert isinstance(requests_seen[0].symbols, str)
    assert requests_seen[0].symbols == "BAC,NVDA"
    assert r_alice["applied_symbols"] == ["BAC", "NVDA"]
    assert r_alice["cache_source"] == "alpaca"
    assert r_bob["cache_source"] == "ram"


def test_holdings_news_caps_to_top_15_positions_by_value(monkeypatch):
    headers = register_and_login("whale_holder")
    with SessionLocal() as db:
        user = db.query(models.User).filter(models.User.username == "whale_holder").first()
        # Insert 18 positions valued from $100 (SYMAA) up to $1,800 (SYMAR)
        for idx in range(18):
            ticker = f"SYM{chr(65 + idx)}"
            db.add(
                models.Portfolio(
                    user_id=user.id,
                    symbol=ticker,
                    quantity=Decimal(str(idx + 1)),
                    average_buy_price=Decimal("100.00"),
                )
            )
        db.commit()

    seen_symbols = []
    monkeypatch.setattr(
        market_data.news_client,
        "get_news",
        lambda req: (seen_symbols.append(req.symbols), _news_set())[1],
    )

    resp = client.get("/market/news?scope=holdings", headers=headers)
    assert resp.status_code == 200
    applied = resp.json()["applied_symbols"]
    assert len(applied) == 15
    # Smallest 3 positions (SYMA=$100, SYMB=$200, SYMC=$300) are excluded
    assert "SYMA" not in applied
    assert "SYMB" not in applied
    assert "SYMC" not in applied
    assert "SYMR" in applied
    assert seen_symbols == [",".join(sorted(applied))]


def test_symbol_override_and_stale_fallback_and_unsafe_urls(monkeypatch):
    headers = register_and_login("news_override")
    monkeypatch.setattr(
        market_data.news_client,
        "get_news",
        lambda req: _news_set(
            _fake_article(
                url="javascript:alert(1)",
                images=[SimpleNamespace(size="small", url="https://img.example.com/small.jpg")],
                symbols=["nvda"],
            )
        ),
    )

    resp1 = client.get("/market/news?scope=holdings&symbol=nvda", headers=headers)
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["scope"] == "symbol"
    assert body1["applied_symbols"] == ["NVDA"]
    assert body1["articles"][0]["url"] == ""  # unsafe scheme rejected
    assert body1["articles"][0]["image_url"] == "https://img.example.com/small.jpg"

    # Expire live TTL entry and simulate Alpaca 429 rate limit -> serves stale cache
    market_data.news_cache.clear()
    monkeypatch.setattr(
        market_data.news_client,
        "get_news",
        lambda req: (_ for _ in ()).throw(APIError('{"message": "too many requests"}')),
    )
    resp_stale = client.get("/market/news?symbol=NVDA", headers=headers)
    assert resp_stale.status_code == 200
    assert resp_stale.json()["is_stale"] is True
    assert len(resp_stale.json()["articles"]) == 1


def test_news_inflight_coalescing_runs_single_alpaca_call(monkeypatch):
    call_count = 0
    lock = threading.Lock()

    def slow_news(req):
        nonlocal call_count
        time.sleep(0.05)
        with lock:
            call_count += 1
        return _news_set(_fake_article())

    monkeypatch.setattr(market_data.news_client, "get_news", slow_news)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: market_data.get_market_news(scope="all", limit=25), range(8)))

    assert call_count == 1
    assert all(len(r["articles"]) == 1 for r in results)


def test_us_listed_symbols_includes_alpaca_us_tickers_and_excludes_non_us_tickers(monkeypatch):
    headers = register_and_login("news_us_filter")
    monkeypatch.setattr(
        market_data.news_client,
        "get_news",
        lambda req: _news_set(
            _fake_article(
                article_id=101,
                symbols=["SBUX", "NVDA", "SPCX", "GOOG", "LMT", "LLY", "MRK", "RIVN", "C"],
            ),
            _fake_article(
                article_id=102,
                symbols=["TYRES", "FSECURE", "BNP", "MFI", "NVDA"],
            ),
        ),
    )

    resp = client.get("/market/news", headers=headers)
    assert resp.status_code == 200
    articles = resp.json()["articles"]
    assert articles[0]["us_listed_symbols"] == ["SBUX", "NVDA", "SPCX", "GOOG", "LMT", "LLY", "MRK", "RIVN", "C"]
    # Non-US fiscal.ai tickers (TYRES, FSECURE, BNP, MFI) are excluded; NVDA stays included
    assert articles[1]["symbols"] == ["TYRES", "FSECURE", "BNP", "MFI", "NVDA"]
    assert articles[1]["us_listed_symbols"] == ["NVDA"]


def test_us_listed_symbols_degrades_gracefully_when_asset_list_fails_on_cold_start(monkeypatch):
    headers = register_and_login("news_cold_assets")
    market_data.clear_stock_list_cache()
    monkeypatch.setattr(
        market_data.trading_client,
        "get_all_assets",
        lambda filter=None: (_ for _ in ()).throw(APIError('{"message": "service unavailable"}')),
    )
    monkeypatch.setattr(
        market_data.news_client,
        "get_news",
        lambda req: _news_set(_fake_article(symbols=["NVDA", "TYRES"])),
    )

    resp = client.get("/market/news", headers=headers)
    assert resp.status_code == 200
    art = resp.json()["articles"][0]
    assert art["symbols"] == ["NVDA", "TYRES"]
    assert art["us_listed_symbols"] == []
