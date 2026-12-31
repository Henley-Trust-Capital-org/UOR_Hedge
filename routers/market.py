import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query

import models
import schemas
from dependencies import get_current_user, get_current_user_id
from market_data import (
    get_company_names,
    get_historical_bars,
    get_market_news,
    get_market_screener,
    get_priced_equity_quote,
    get_top_held_symbols,
    get_tradable_stocks,
)

router = APIRouter(prefix="/market", tags=["Market Data"])
_SYMBOL_RE = re.compile(r"^[A-Z.]{1,10}$")


@router.get("/screener", response_model=schemas.MarketScreenerResponse)
def list_market_screener(
    view: Annotated[schemas.ScreenerView, Query(description="Screener view: actives, gainers, or losers")] = "actives",
    by: Annotated[schemas.ScreenerActivesBy, Query(description="Ranking metric for actives: volume or trades")] = "volume",
    top: Annotated[int, Query(ge=1, le=50)] = 25,
    user_id: str = Depends(get_current_user_id),
):
    """Most Active stocks and Top Market Movers (Gainers / Losers) from Alpaca with a shared 2-minute cache."""
    return get_market_screener(view=view, by=by, top=top)


@router.get("/news", response_model=schemas.MarketNewsResponse)
def list_market_news(
    scope: Annotated[Literal["all", "holdings"], Query(description="News feed scope: all or holdings")] = "all",
    symbol: Annotated[str | None, Query(max_length=16, description="Optional single ticker override, e.g. NVDA")] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
    user_id: str = Depends(get_current_user_id),
):
    """Sanitized, cached market news across all stocks, the member's holdings, or a single ticker."""
    if symbol is not None and symbol.strip():
        cleaned = symbol.strip().upper()
        if not _SYMBOL_RE.fullmatch(cleaned):
            raise HTTPException(status_code=422, detail=f"Invalid ticker symbol '{symbol}'.")
        return get_market_news(scope="symbol", symbols=[cleaned], limit=limit)

    if scope == "holdings":
        held_symbols = get_top_held_symbols(user_id)
        return get_market_news(scope="holdings", symbols=held_symbols, limit=limit)

    return get_market_news(scope="all", symbols=None, limit=limit)


@router.get("/bars/{symbol}", response_model=schemas.MarketBarsResponse)
def get_market_bars(
    symbol: Annotated[str, Path(pattern=r"^[A-Za-z.]{1,10}$", examples=["NVDA"])],
    range: Annotated[schemas.BarRange, Query(description="Fixed timeframe: 1D, 1W, 1M, 1Y, or 5Y")] = "1D",
    current_user: models.User = Depends(get_current_user),
):
    """Historical price + volume bars for the Trade page chart using hybrid RAM + DB caching."""
    return get_historical_bars(symbol.upper(), range)


@router.get("/quote/{symbol}", response_model=schemas.QuoteResponse)
def get_quote(
    symbol: Annotated[str, Path(pattern=r"^[A-Za-z.]{1,10}$", examples=["AAPL"])],
    current_user: models.User = Depends(get_current_user)
):
    """Live IEX quote (with deterministic spread clamping when wide) matching simulated order execution 1:1."""
    symbol = symbol.upper()
    priced = get_priced_equity_quote(symbol)
    name = get_company_names([symbol])[symbol]

    bid = float(priced.bid) if priced.bid is not None else None
    ask = float(priced.ask) if priced.ask is not None else None
    last_price = float(priced.last_price) if priced.last_price is not None else None
    spread = float(priced.spread) if priced.spread is not None else None
    spread_bps = float(priced.spread_bps) if priced.spread_bps is not None else None
    raw_iex_bid = float(priced.raw_iex_bid) if priced.raw_iex_bid is not None else None
    raw_iex_ask = float(priced.raw_iex_ask) if priced.raw_iex_ask is not None else None

    return {
        "symbol": priced.symbol,
        "name": name,
        "bid": bid,
        "ask": ask,
        "last_price": last_price,
        "spread": spread,
        "spread_bps": spread_bps,
        "pricing_mode": priced.pricing_mode,
        "liquidity_tier": priced.liquidity_tier,
        "raw_iex_bid": raw_iex_bid,
        "raw_iex_ask": raw_iex_ask,
        "is_fillable": priced.is_fillable,
        "unfillable_reason": priced.unfillable_reason,
        "feed": priced.feed,
        "last_trade_price": last_price,
        "bid_price": bid,
        "ask_price": ask,
    }


def _match_rank(stock: dict, query: str) -> int | None:
    """How well a stock matches the search text: lower is better, None means no match."""
    symbol, name_words = stock["symbol"], stock["name"].lower().split()
    if symbol == query.upper():
        return 0                                   # exact ticker: "AAPL"
    if symbol.startswith(query.upper()):
        return 1                                   # ticker starts with it: "AA" -> AAPL
    if any(word.startswith(query.lower()) for word in name_words):
        return 2                                   # a word in the name starts with it: "app" -> Apple Inc.
    if query.lower() in stock["name"].lower():
        return 3                                   # anywhere in the name
    return None


@router.get("/search", response_model=list[schemas.StockSearchResult])
def search_stocks(
    q: Annotated[str, Query(min_length=1, max_length=50, examples=["apple"])],
    limit: Annotated[int, Query(ge=1, le=25)] = 10,
    current_user: models.User = Depends(get_current_user)
):
    """Finds stocks by ticker or company name, best matches first, for the trading screen's search box."""
    query = q.strip()
    if not query:
        return []

    matches = []
    for stock in get_tradable_stocks():
        rank = _match_rank(stock, query)
        if rank is not None:
            matches.append((rank, len(stock["symbol"]), stock["symbol"], stock))

    # Best rank first; among equals, shorter tickers first (AAPL before AAPLW), then alphabetical
    matches.sort(key=lambda match: match[:3])
    return [stock for *_, stock in matches[:limit]]