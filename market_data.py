"""Everything that talks to Alpaca lives here."""
import html
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from decimal import Decimal
from zoneinfo import ZoneInfo

from alpaca.common.exceptions import APIError
from alpaca.data.enums import (
    Adjustment,
    CorporateActionsType,
    DataFeed,
    MarketType,
    MostActivesBy,
)
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.corporate_actions import CorporateActionsClient
from alpaca.data.historical.news import NewsClient
from alpaca.data.historical.screener import ScreenerClient
from alpaca.data.requests import (
    CorporateActionsRequest,
    MarketMoversRequest,
    MostActivesRequest,
    NewsRequest,
    StockBarsRequest,
    StockLatestTradeRequest,
    StockSnapshotRequest,
)
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import AssetClass, AssetStatus
from alpaca.trading.requests import GetAssetsRequest
from cachetools import LRUCache, TTLCache
from fastapi import HTTPException, status
from requests.exceptions import RequestException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import models
from config import ALPACA_API_KEY, ALPACA_DATA_FEED, ALPACA_SECRET_KEY
from database import SessionLocal
from money import to_decimal
from pricing_engine import (
    TIER_1_SYMBOLS,
    PricedEquityQuote,
    classify_liquidity_tier,
    compute_equity_quote,
)

if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
    raise ValueError(
        "Alpaca API keys missing! Ensure your .env contains ALPACA_API_KEY and ALPACA_SECRET_KEY."
    )

stock_data_client = StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
logger = logging.getLogger(__name__)
# Only used to list stocks. raw_data=True returns Alpaca's plain JSON (dicts) instead of alpaca-py models,
# so a new exchange the library doesn't know yet (e.g. TXSE) can't make the whole list fail to load.
trading_client = TradingClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, paper=True, raw_data=True)

# Splits and dividends. raw_data=True for the same reason, and because alpaca-py's models drop each action's id
corporate_actions_client = CorporateActionsClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, raw_data=True)
news_client = NewsClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
screener_client = ScreenerClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)

def get_latest_price(symbol: str) -> float:
    """Returns the last real-time IEX traded price for one symbol, or raises a 400 if Alpaca can't price it."""
    try:
        request_params = StockLatestTradeRequest(symbol_or_symbols=symbol, feed=DataFeed.IEX)
        latest_trade = stock_data_client.get_stock_latest_trade(request_params)
        trade = latest_trade[symbol]
        price = float(trade.price)
        _remember_latest_trade(symbol, price, getattr(trade, "timestamp", None))
        return price
    except (APIError, KeyError) as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to fetch market price for '{symbol}'. Verify ticker symbol."
        ) from err


def get_latest_prices(symbols: list[str]) -> dict[str, float]:
    """Returns {symbol: last real-time IEX traded price} for many symbols using ONE Alpaca request."""
    if not symbols:
        return {}
    try:
        request_params = StockLatestTradeRequest(symbol_or_symbols=symbols, feed=DataFeed.IEX)
        latest_trades = stock_data_client.get_stock_latest_trade(request_params)
        prices = {}
        for symbol in symbols:
            trade = latest_trades[symbol]
            price = float(trade.price)
            _remember_latest_trade(symbol, price, getattr(trade, "timestamp", None))
            prices[symbol] = price
        return prices
    except (APIError, KeyError) as err:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not fetch live prices from the market data provider. Try again shortly."
        ) from err

def get_batched_latest_prices(
    symbols: list[str],
    *,
    optional_symbols: set[str] | None = None,
) -> dict[str, float]:
    """Return {SYMBOL: price}, reusing warm cache entries and fetching missing symbols in ONE call.

    Symbols in `optional_symbols` (e.g. "SPY") degrade gracefully if missing from the provider response
    or if only optional symbols needed fetching and Alpaca failed.
    """
    unique = sorted({sym.upper() for sym in symbols if sym})
    if not unique:
        return {}
    optional = {sym.upper() for sym in (optional_symbols or set())}

    prices: dict[str, float] = {}
    missing: list[str] = []
    with _bars_cache_lock:
        for sym in unique:
            cached_price = _latest_price_cache.get(sym)
            if cached_price is not None:
                prices[sym] = cached_price
            else:
                missing.append(sym)

    if not missing:
        return prices

    only_optional_missing = all(sym in optional for sym in missing)
    try:
        request_params = StockLatestTradeRequest(symbol_or_symbols=missing, feed=DataFeed.IEX)
        latest_trades = stock_data_client.get_stock_latest_trade(request_params)
    except (APIError, RequestException) as err:
        if only_optional_missing:
            logger.warning("Optional live price fetch failed for %s; degrading gracefully", missing)
            return prices
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not fetch live prices from the market data provider. Try again shortly.",
        ) from err

    for sym in missing:
        try:
            trade = latest_trades[sym]
        except KeyError as err:
            if sym in optional:
                continue
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not fetch live prices from the market data provider. Try again shortly.",
            ) from err
        price = float(trade.price)
        _remember_latest_trade(sym, price, getattr(trade, "timestamp", None))
        prices[sym] = price

    return prices


# ---------- Live IEX equity quote + execution pricing (shared 10s TTL cache + coalescing) ----------

EQUITY_QUOTE_TTL_SECONDS = 10
_quote_cache_lock = threading.RLock()
equity_quote_cache: TTLCache = TTLCache(maxsize=200, ttl=EQUITY_QUOTE_TTL_SECONDS)
_adv_dollar_volume_cache: TTLCache = TTLCache(maxsize=500, ttl=3600)


def _quote_now_utc() -> datetime:
    """Current UTC clock for live quote freshness and market-hours checks."""
    return datetime.now(timezone.utc)


def clear_quote_caches() -> None:
    """Clear live equity quote and cached ADV tier caches (used by tests)."""
    with _quote_cache_lock:
        equity_quote_cache.clear()
        _adv_dollar_volume_cache.clear()


def _bar_dollar_volume(bar) -> Decimal | None:
    if bar is None:
        return None
    close_val = _to_float(_field(bar, "close"))
    vol_val = _to_int(_field(bar, "volume"))
    if close_val is None or vol_val is None or close_val <= 0 or vol_val <= 0:
        return None
    return to_decimal(close_val) * Decimal(vol_val)


def _lookup_cached_adv_dollar_volume(symbol: str) -> Decimal | None:
    """Estimate 20-day average daily dollar volume from RAM/DB DailyBar caches with zero Alpaca API calls."""
    if symbol in TIER_1_SYMBOLS:
        return None

    with _bars_cache_lock:
        hot = daily_hot_cache.get(symbol)
    if hot is not None and hot.get("rows"):
        recent = hot["rows"][-20:]
        total = sum(
            (to_decimal(close_val) * Decimal(vol_val) for _, close_val, vol_val in recent if close_val > 0 and vol_val > 0),
            Decimal("0"),
        )
        return (total / Decimal(len(recent))) if total > 0 else None

    with _quote_cache_lock:
        if symbol in _adv_dollar_volume_cache:
            cached_adv = _adv_dollar_volume_cache[symbol]
            return cached_adv if cached_adv > 0 else None

    with SessionLocal() as db:
        rows = (
            db.query(models.DailyBar.close, models.DailyBar.volume)
            .filter(models.DailyBar.symbol == symbol)
            .order_by(models.DailyBar.bar_date.desc())
            .limit(20)
            .all()
        )

    if not rows:
        with _quote_cache_lock:
            _adv_dollar_volume_cache[symbol] = Decimal("0")
        return None

    valid_dvs = [
        Decimal(str(close_val)) * Decimal(int(vol_val))
        for close_val, vol_val in rows
        if close_val is not None and vol_val is not None and float(close_val) > 0 and int(vol_val) > 0
    ]
    adv = (sum(valid_dvs, Decimal("0")) / Decimal(len(valid_dvs))) if valid_dvs else Decimal("0")
    with _quote_cache_lock:
        _adv_dollar_volume_cache[symbol] = adv
    return adv if adv > 0 else None


def get_priced_equity_quote(symbol: str) -> PricedEquityQuote:
    """Single IEX-only pricing path shared by GET /market/quote/{symbol} and POST /trade/buy|sell.

    Fetches a real-time IEX snapshot (never falling back to 15-minute delayed SIP), classifies liquidity
    tier without extra Alpaca calls, and applies deterministic spread clamping via pricing_engine.
    """
    sym = symbol.strip().upper()
    with _quote_cache_lock:
        cached = equity_quote_cache.get(sym)
    if cached is not None:
        return cached

    with _get_bucket_lock(sym, "QUOTE"):
        with _quote_cache_lock:
            cached = equity_quote_cache.get(sym)
        if cached is not None:
            return cached

        try:
            req = StockSnapshotRequest(symbol_or_symbols=sym, feed=DataFeed.IEX)
            snapshots = stock_data_client.get_stock_snapshot(req)
            snapshot = snapshots[sym] if isinstance(snapshots, dict) else getattr(snapshots, sym, None)
            if snapshot is None:
                raise KeyError(sym)
        except (APIError, KeyError) as err:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Failed to fetch market price for '{sym}'. Verify ticker symbol.",
            ) from err
        except RequestException as err:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not fetch live quote from the market data provider. Try again shortly.",
            ) from err

        quote_obj = _field(snapshot, "latest_quote")
        trade_obj = _field(snapshot, "latest_trade")
        daily_bar = _field(snapshot, "daily_bar")
        prev_bar = _field(snapshot, "previous_daily_bar")

        raw_bid = _field(quote_obj, "bid_price") if quote_obj is not None else None
        raw_ask = _field(quote_obj, "ask_price") if quote_obj is not None else None
        quote_ts = _field(quote_obj, "timestamp") if quote_obj is not None else None

        trade_price = _field(trade_obj, "price") if trade_obj is not None else None
        trade_ts = _field(trade_obj, "timestamp") if trade_obj is not None else None

        trade_float = _to_float(trade_price)
        if trade_float is not None and trade_float > 0:
            _remember_latest_trade(sym, trade_float, trade_ts if isinstance(trade_ts, datetime) else None)

        cached_adv = _lookup_cached_adv_dollar_volume(sym)
        prev_dv = _bar_dollar_volume(prev_bar)
        curr_dv = _bar_dollar_volume(daily_bar)
        effective_adv = cached_adv if cached_adv is not None else prev_dv

        tier = classify_liquidity_tier(
            sym,
            avg_daily_dollar_volume=effective_adv,
            current_day_dollar_volume=curr_dv,
        )
        priced = compute_equity_quote(
            symbol=sym,
            raw_bid=raw_bid,
            raw_ask=raw_ask,
            latest_trade=trade_price,
            quote_ts=quote_ts if isinstance(quote_ts, datetime) else None,
            trade_ts=trade_ts if isinstance(trade_ts, datetime) else None,
            liquidity_tier=tier,
            now_utc=_quote_now_utc(),
            feed=DataFeed.IEX.value,
        )
        with _quote_cache_lock:
            equity_quote_cache[sym] = priced
        return priced


def get_daily_closes(symbols: list[str], lookback_days: int = 365) -> dict[str, list[float]]:
    """Daily closing prices (oldest first) for each symbol, using ONE Alpaca request.

    Only trading days that every symbol has a bar for are kept, so the lists line up day by day.
    """
    if not symbols:
        return {}
    now = datetime.now(timezone.utc)
    try:
        request_params = StockBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=TimeFrame.Day,
            start=now - timedelta(days=lookback_days),
            end=now - timedelta(minutes=15),   # free plans can't query the most recent 15 minutes
            adjustment=Adjustment.ALL,         # adjust for splits/dividends so they don't look like crashes
        )
        bars = stock_data_client.get_stock_bars(request_params)
        closes_by_date = {
            symbol: {bar.timestamp.date(): float(bar.close) for bar in bars[symbol]}
            for symbol in symbols
        }
    except (APIError, KeyError) as err:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not fetch historical prices from the market data provider. Try again shortly."
        ) from err

    shared_dates = sorted(set.intersection(*(set(dates) for dates in closes_by_date.values())))
    return {symbol: [closes_by_date[symbol][date] for date in shared_dates] for symbol in symbols}


# ---------- Stock list (for search) ----------

STOCK_LIST_MAX_AGE_SECONDS = 24 * 60 * 60   # the list of listed companies barely changes within a day
_stock_list_cache = {"stocks": [], "loaded_at": None}
_us_symbols_lock = threading.Lock()
_us_symbols_cache: TTLCache = TTLCache(maxsize=1, ttl=STOCK_LIST_MAX_AGE_SECONDS)
_us_symbols_stale: frozenset[str] = frozenset()


def get_tradable_stocks() -> list[dict]:
    """Every active, tradable US stock as {"symbol", "name", "exchange"}.

    Alpaca returns about 10,000 of them, so the list is downloaded once and kept in memory for a day.
    """
    global _us_symbols_stale
    loaded_at = _stock_list_cache["loaded_at"]
    if loaded_at is not None and time.monotonic() - loaded_at < STOCK_LIST_MAX_AGE_SECONDS:
        return _stock_list_cache["stocks"]

    try:
        assets = trading_client.get_all_assets(
            GetAssetsRequest(status=AssetStatus.ACTIVE, asset_class=AssetClass.US_EQUITY)
        )
    except APIError as err:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not fetch the list of stocks from the market data provider. Try again shortly."
        ) from err

    stocks = [
        {"symbol": asset["symbol"], "name": asset.get("name") or "", "exchange": asset.get("exchange") or ""}
        for asset in assets
        if asset.get("tradable")
    ]
    _stock_list_cache["stocks"] = stocks
    _stock_list_cache["loaded_at"] = time.monotonic()
    _company_names.update({stock["symbol"]: stock["name"] for stock in stocks})

    # Store only uppercase symbol strings in a compact frozenset for O(1) US-listing checks
    symbol_set = frozenset(stock["symbol"].upper() for stock in stocks if stock.get("symbol"))
    with _us_symbols_lock:
        _us_symbols_cache["us"] = symbol_set
        _us_symbols_stale = symbol_set
    return stocks


def get_us_listed_symbols() -> frozenset[str]:
    """Cached frozenset of active US-listed Alpaca ticker symbols (24h TTL, graceful fallback on errors)."""
    with _us_symbols_lock:
        cached = _us_symbols_cache.get("us")
    if cached is not None:
        return cached

    try:
        get_tradable_stocks()
    except (HTTPException, APIError, RequestException):
        logger.warning("Could not refresh Alpaca US-listed symbol set; falling back to last known set")
        with _us_symbols_lock:
            return _us_symbols_stale

    with _us_symbols_lock:
        return _us_symbols_cache.get("us", _us_symbols_stale)


def get_cached_us_listed_symbols() -> frozenset[str]:
    """RAM-only US-listed Alpaca ticker symbols (never triggers an Alpaca network request)."""
    with _us_symbols_lock:
        cached = _us_symbols_cache.get("us")
        return cached if cached is not None else _us_symbols_stale


def clear_stock_list_cache() -> None:
    """Forget the cached stock list (used by tests so each one starts fresh)."""
    global _us_symbols_stale
    _stock_list_cache["stocks"] = []
    _stock_list_cache["loaded_at"] = None
    _company_names.clear()
    with _us_symbols_lock:
        _us_symbols_cache.clear()
        _us_symbols_stale = frozenset()
    

# ---------- Company names (for showing "Apple Inc." next to "AAPL") ----------

# Names never expire: a company's name almost never changes, and the dashboard refreshes every 30 seconds
_company_names: dict[str, str] = {}


def get_company_names(symbols: list[str]) -> dict[str, str]:
    """{symbol: company name}, e.g. {"AAPL": "Apple Inc. Common Stock"}. "" when the name can't be found.

    Each name is fetched from Alpaca once, then remembered. A name is only a nice-to-have, so if Alpaca
    can't answer, this returns "" for now (and tries again next time) instead of failing the whole page.
    """
    for symbol in symbols:
        if symbol in _company_names:
            continue
        try:
            asset = trading_client.get_asset(symbol)
        except (APIError, RequestException):
            continue  # not remembered, so the next request tries again
        _company_names[symbol] = asset.get("name") or ""
    return {symbol: _company_names.get(symbol, "") for symbol in symbols}



# ---------- Corporate actions (splits and dividends) ----------

# Alpaca filters corporate actions by process date, which for a cash dividend is its pay date (often weeks
# after the ex-date). To catch every action whose ex-date is in range, ask for this many days past the end.
CORPORATE_ACTIONS_LOOKAHEAD_DAYS = 90


class MarketDataError(RuntimeError):
    """Alpaca couldn't answer. Raised outside web requests, where an HTTPException would mean nothing."""


@dataclass(frozen=True)
class CorporateAction:
    """A split or cash dividend, in our own shape so the rest of the app never sees Alpaca's format."""
    id: str                               # Alpaca's id: lets us apply each action exactly once
    kind: str                             # "split" or "cash_dividend"
    symbol: str
    ex_date: date                         # first day the stock trades at the new price / without the dividend
    payable_date: date                    # day dividend cash is paid (the ex-date if Alpaca doesn't give one)
    ratio: Decimal | None = None          # splits: new shares per old share (4 for 4-for-1, 0.1 for 1-for-10)
    cash_per_share: Decimal | None = None # cash dividends: dollars paid per share held


def get_corporate_actions(symbols: list[str], start: date, end: date) -> list[CorporateAction]:
    """Every split and cash dividend for these symbols with an ex-date from start to end (inclusive), oldest first.

    Other kinds of action (mergers, spin-offs, symbol changes...) are left out on purpose.
    """
    if not symbols:
        return []
    try:
        raw = corporate_actions_client.get_corporate_actions(
            CorporateActionsRequest(
                symbols=symbols,
                types=[
                    CorporateActionsType.FORWARD_SPLIT,
                    CorporateActionsType.REVERSE_SPLIT,
                    CorporateActionsType.CASH_DIVIDEND,
                ],
                start=start,
                end=end + timedelta(days=CORPORATE_ACTIONS_LOOKAHEAD_DAYS),
                limit=None,  # no cap: follow every page Alpaca returns
            )
        )
    except (APIError, RequestException) as err:  # RequestException: Alpaca couldn't be reached at all
        raise MarketDataError("Could not fetch splits and dividends from Alpaca.") from err

    actions = []
    for item in raw.get("forward_splits", []) + raw.get("reverse_splits", []):
        actions.append(_to_corporate_action(
            item, "split", ratio=to_decimal(item["new_rate"]) / to_decimal(item["old_rate"])
        ))
    for item in raw.get("cash_dividends", []):
        actions.append(_to_corporate_action(item, "cash_dividend", cash_per_share=to_decimal(item["rate"])))
    in_range = [action for action in actions if start <= action.ex_date <= end]
    return sorted(in_range, key=lambda action: (action.ex_date, action.symbol))

def _to_corporate_action(item: dict, kind: str, **amount) -> CorporateAction:
    ex_date = date.fromisoformat(item["ex_date"])
    payable_date = item.get("payable_date")
    return CorporateAction(
        id=item["id"],
        kind=kind,
        symbol=item["symbol"],
        ex_date=ex_date,
        payable_date=date.fromisoformat(payable_date) if payable_date else ex_date,
        **amount,
    )


# ---------- Historical price + volume bars (Trade page chart, hybrid RAM + DB cache) ----------

NEW_YORK = ZoneInfo("America/New_York")
MARKET_OPEN_ET = dt_time(9, 30)
MARKET_CLOSE_ET = dt_time(16, 0)
DAILY_SETTLE_TIME_ET = dt_time(16, 16)  # 16 minutes past 16:00 ET so SIP daily bar is outside the 15-min window

DAILY_RANGE_DAYS = {"1M": 30, "1Y": 365, "5Y": 1825}

_bars_cache_lock = threading.RLock()
intraday_1d_cache: TTLCache = TTLCache(maxsize=100, ttl=180)
intraday_1w_cache: TTLCache = TTLCache(maxsize=100, ttl=900)
daily_hot_cache: TTLCache = TTLCache(maxsize=200, ttl=1800)
daily_checked_cache: TTLCache = TTLCache(maxsize=500, ttl=3600)
_intraday_stale_cache: LRUCache = LRUCache(maxsize=200)
_latest_trade_cache: TTLCache = TTLCache(maxsize=200, ttl=120)
_latest_price_cache: TTLCache = TTLCache(maxsize=200, ttl=120)

_inflight_locks_guard = threading.Lock()
_inflight_locks: dict[tuple[str, str], threading.Lock] = {}


def _get_bucket_lock(symbol: str, bucket: str) -> threading.Lock:
    key = (symbol, bucket)
    with _inflight_locks_guard:
        lock = _inflight_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _inflight_locks[key] = lock
        return lock


def _remember_latest_trade(symbol: str, price: float, timestamp: datetime | None) -> None:
    key = symbol.upper()
    with _bars_cache_lock:
        _latest_price_cache[key] = price
        if timestamp is not None:
            ts_utc = timestamp.astimezone(timezone.utc) if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)
            _latest_trade_cache[key] = (price, ts_utc)


def clear_bars_caches() -> None:
    """Clear all historical bar caches and latest-trade cache (used by tests)."""
    with _bars_cache_lock:
        intraday_1d_cache.clear()
        intraday_1w_cache.clear()
        daily_hot_cache.clear()
        daily_checked_cache.clear()
        _intraday_stale_cache.clear()
        _latest_trade_cache.clear()
        _latest_price_cache.clear()
        raw_history_cache.clear()
        _raw_history_stale_cache.clear()
        previous_close_cache.clear()
        spy_closes_cache.clear()
        _spy_closes_stale.clear()


def _parse_feed(name: str) -> DataFeed:
    return DataFeed.SIP if name == "sip" else DataFeed.IEX


def _volume_note_for(feed_name: str) -> str:
    return "IEX venue volume only" if feed_name == "iex" else "Consolidated US market volume"


def _extract_symbol_bars(barset, symbol: str) -> list:
    if hasattr(barset, "data") and isinstance(barset.data, dict):
        return list(barset.data.get(symbol, []))
    if isinstance(barset, dict):
        return list(barset.get(symbol, []))
    try:
        return list(barset[symbol])
    except KeyError:
        return []


def _to_utc(ts: datetime) -> datetime:
    return ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _request_bars(
    symbol_or_symbols: str | list[str],
    timeframe: TimeFrame,
    start: datetime | date,
    end: datetime,
    limit: int,
    preferred_feed: DataFeed,
    adjustment: Adjustment = Adjustment.SPLIT,
):
    """ONE Alpaca bars request with an explicit limit, falling back SIP -> IEX. Returns (barset, feed name)."""
    feeds_to_try = [preferred_feed]
    if preferred_feed == DataFeed.SIP:
        feeds_to_try.append(DataFeed.IEX)  # the free plan rejects recent SIP data

    for index, feed in enumerate(feeds_to_try):
        try:
            req = StockBarsRequest(
                symbol_or_symbols=symbol_or_symbols,
                timeframe=timeframe,
                start=start,
                end=end,
                limit=limit,
                adjustment=adjustment,
                feed=feed,
            )
            return stock_data_client.get_stock_bars(req), feed.value
        except APIError:
            if index == len(feeds_to_try) - 1:
                raise
    raise AssertionError("unreachable")


def _fetch_bars_from_alpaca(
    symbol: str,
    timeframe: TimeFrame,
    start: datetime | date,
    end: datetime,
    limit: int,
    preferred_feed: DataFeed,
) -> tuple[list, str]:
    """Split-adjusted bars for one symbol in ONE Alpaca call."""
    barset, feed = _request_bars(symbol, timeframe, start, end, limit, preferred_feed)
    return _extract_symbol_bars(barset, symbol), feed


def _sanitize_intraday_bars(raw_bars: list, max_sessions: int) -> tuple[list[dict], date | None]:
    """Filter to regular US market hours (09:30-16:00 ET), keep latest sessions, dedupe & sort ascending."""
    regular: list[tuple[date, int, float, int]] = []
    for bar in raw_bars:
        ts_utc = _to_utc(bar.timestamp)
        ts_et = ts_utc.astimezone(NEW_YORK)
        if MARKET_OPEN_ET <= ts_et.time() <= MARKET_CLOSE_ET:
            regular.append((ts_et.date(), int(ts_utc.timestamp()), round(float(bar.close), 4), int(bar.volume)))

    if not regular:
        return [], None

    session_dates = sorted({row[0] for row in regular})
    kept_dates = set(session_dates[-max_sessions:])
    by_time: dict[int, dict] = {}
    for session_date, unix_ts, close_val, vol_val in regular:
        if session_date in kept_dates:
            by_time[unix_ts] = {"time": unix_ts, "close": close_val, "volume": vol_val}

    ordered = [by_time[ts] for ts in sorted(by_time)]
    return ordered, session_dates[-1]


def _stitch_live_snapshot(symbol: str, bars: list[dict], session_date: date | None) -> list[dict]:
    """Append or update the right edge of 1D bars from the cached latest trade without extra Alpaca calls."""
    if not bars or session_date is None:
        return list(bars)

    with _bars_cache_lock:
        cached_trade = _latest_trade_cache.get(symbol)
    if cached_trade is None:
        return list(bars)

    price, ts_utc = cached_trade
    ts_et = ts_utc.astimezone(NEW_YORK)
    if ts_et.date() != session_date or not (MARKET_OPEN_ET <= ts_et.time() <= MARKET_CLOSE_ET):
        return list(bars)

    trade_unix = int(ts_utc.timestamp())
    last_bar = bars[-1]
    if trade_unix < last_bar["time"]:
        return list(bars)

    stitched = [dict(bar) for bar in bars]
    if trade_unix == last_bar["time"]:
        stitched[-1]["close"] = round(price, 4)
    else:
        stitched.append({"time": trade_unix, "close": round(price, 4), "volume": 0})
    return stitched


def _latest_completed_trading_day(now_utc: datetime) -> date:
    """Most recent US weekday whose closing bar is settled (after 16:16 ET)."""
    now_et = now_utc.astimezone(NEW_YORK)
    candidate = now_et.date()
    if now_et.weekday() < 5 and now_et.time() >= DAILY_SETTLE_TIME_ET:
        return candidate
    candidate -= timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def _read_daily_bars_from_db(symbol: str) -> list[tuple[date, float, int]]:
    with SessionLocal() as db:
        rows = (
            db.query(models.DailyBar)
            .filter(models.DailyBar.symbol == symbol)
            .order_by(models.DailyBar.bar_date.asc())
            .all()
        )
        return [(row.bar_date, round(float(row.close), 4), int(row.volume)) for row in rows]


def _bulk_insert_daily_bars(symbol: str, rows: list[tuple[date, float, int]]) -> None:
    if not rows:
        return
    payload = [
        {
            "symbol": symbol,
            "bar_date": bar_date,
            "close": to_decimal(close_val),
            "volume": int(vol_val),
        }
        for bar_date, close_val, vol_val in rows
    ]
    with SessionLocal() as db:
        dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
        if dialect == "postgresql":
            stmt = pg_insert(models.DailyBar).values(payload).on_conflict_do_nothing(
                index_elements=["symbol", "bar_date"]
            )
        else:
            stmt = sqlite_insert(models.DailyBar).values(payload).on_conflict_do_nothing(
                index_elements=["symbol", "bar_date"]
            )
        db.execute(stmt)
        db.commit()


def _parse_alpaca_daily_bars(raw_bars: list) -> list[tuple[date, float, int]]:
    by_date: dict[date, tuple[float, int]] = {}
    for bar in raw_bars:
        bar_date = _to_utc(bar.timestamp).astimezone(NEW_YORK).date()
        by_date[bar_date] = (round(float(bar.close), 4), int(bar.volume))
    return [(d, by_date[d][0], by_date[d][1]) for d in sorted(by_date)]


def _slice_daily_bars(rows: list[tuple[date, float, int]], range_key: str) -> list[dict]:
    if not rows:
        return []
    days = DAILY_RANGE_DAYS[range_key]
    cutoff = rows[-1][0] - timedelta(days=days)
    return [
        {"time": bar_date.isoformat(), "close": close_val, "volume": vol_val}
        for bar_date, close_val, vol_val in rows
        if bar_date >= cutoff
    ]


def _get_intraday_bars(symbol: str, range_key: str) -> dict:
    cache = intraday_1d_cache if range_key == "1D" else intraday_1w_cache
    stale_key = (symbol, range_key)

    with _bars_cache_lock:
        cached = cache.get(symbol)
    if cached is not None:
        bars = _stitch_live_snapshot(symbol, cached["bars"], cached["session_date"]) if range_key == "1D" else list(cached["bars"])
        return {
            "symbol": symbol,
            "range": range_key,
            "feed": cached["feed"],
            "cache_source": "ram",
            "is_delayed": cached["is_delayed"],
            "is_stale": False,
            "volume_note": _volume_note_for(cached["feed"]),
            "bars": bars,
        }

    with _get_bucket_lock(symbol, range_key):
        with _bars_cache_lock:
            cached = cache.get(symbol)
        if cached is not None:
            bars = _stitch_live_snapshot(symbol, cached["bars"], cached["session_date"]) if range_key == "1D" else list(cached["bars"])
            return {
                "symbol": symbol,
                "range": range_key,
                "feed": cached["feed"],
                "cache_source": "ram",
                "is_delayed": cached["is_delayed"],
                "is_stale": False,
                "volume_note": _volume_note_for(cached["feed"]),
                "bars": bars,
            }

        now_utc = datetime.now(timezone.utc)
        preferred_feed = _parse_feed(ALPACA_DATA_FEED)
        end_dt = now_utc - timedelta(minutes=16) if preferred_feed == DataFeed.SIP else now_utc
        if range_key == "1D":
            timeframe = TimeFrame(5, TimeFrameUnit.Minute)
            start_dt = now_utc - timedelta(days=5)
            max_sessions = 1
        else:
            timeframe = TimeFrame.Hour
            start_dt = now_utc - timedelta(days=10)
            max_sessions = 5

        try:
            raw_bars, used_feed = _fetch_bars_from_alpaca(
                symbol=symbol,
                timeframe=timeframe,
                start=start_dt,
                end=end_dt,
                limit=1000,
                preferred_feed=preferred_feed,
            )
        except (APIError, RequestException) as err:
            with _bars_cache_lock:
                stale = _intraday_stale_cache.get(stale_key)
            if stale is not None:
                bars = _stitch_live_snapshot(symbol, stale["bars"], stale["session_date"]) if range_key == "1D" else list(stale["bars"])
                return {
                    "symbol": symbol,
                    "range": range_key,
                    "feed": stale["feed"],
                    "cache_source": "ram",
                    "is_delayed": stale["is_delayed"],
                    "is_stale": True,
                    "volume_note": _volume_note_for(stale["feed"]),
                    "bars": bars,
                }
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not fetch historical prices from the market data provider. Try again shortly.",
            ) from err

        sanitized, session_date = _sanitize_intraday_bars(raw_bars, max_sessions=max_sessions)
        is_delayed = used_feed == DataFeed.SIP.value
        entry = {"bars": sanitized, "session_date": session_date, "feed": used_feed, "is_delayed": is_delayed}
        with _bars_cache_lock:
            cache[symbol] = entry
            _intraday_stale_cache[stale_key] = entry

        bars = _stitch_live_snapshot(symbol, sanitized, session_date) if range_key == "1D" else list(sanitized)
        return {
            "symbol": symbol,
            "range": range_key,
            "feed": used_feed,
            "cache_source": "alpaca",
            "is_delayed": is_delayed,
            "is_stale": False,
            "volume_note": _volume_note_for(used_feed),
            "bars": bars,
        }


def _get_daily_bars(symbol: str, range_key: str) -> dict:
    with _bars_cache_lock:
        hot = daily_hot_cache.get(symbol)
    if hot is not None:
        return {
            "symbol": symbol,
            "range": range_key,
            "feed": hot["feed"],
            "cache_source": "ram",
            "is_delayed": True,
            "is_stale": False,
            "volume_note": _volume_note_for(hot["feed"]),
            "bars": _slice_daily_bars(hot["rows"], range_key),
        }

    with _get_bucket_lock(symbol, "DAILY"):
        with _bars_cache_lock:
            hot = daily_hot_cache.get(symbol)
        if hot is not None:
            return {
                "symbol": symbol,
                "range": range_key,
                "feed": hot["feed"],
                "cache_source": "ram",
                "is_delayed": True,
                "is_stale": False,
                "volume_note": _volume_note_for(hot["feed"]),
                "bars": _slice_daily_bars(hot["rows"], range_key),
            }

        # Step 2: short DB read (session closes before any outbound HTTP call)
        db_rows = _read_daily_bars_from_db(symbol)
        now_utc = datetime.now(timezone.utc)
        target_day = _latest_completed_trading_day(now_utc)
        end_dt = now_utc - timedelta(minutes=16)

        with _bars_cache_lock:
            already_checked = symbol in daily_checked_cache

        used_feed = DataFeed.SIP.value
        cache_source = "db"
        is_stale = False
        all_rows = db_rows

        if not db_rows:
            # Cold miss: fetch full 5Y history in ONE Alpaca call with explicit limit=2000
            start_day = now_utc.astimezone(NEW_YORK).date() - timedelta(days=DAILY_RANGE_DAYS["5Y"])
            try:
                raw_bars, used_feed = _fetch_bars_from_alpaca(
                    symbol=symbol,
                    timeframe=TimeFrame.Day,
                    start=start_day,
                    end=end_dt,
                    limit=2000,
                    preferred_feed=DataFeed.SIP,
                )
            except (APIError, RequestException) as err:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Could not fetch historical prices from the market data provider. Try again shortly.",
                ) from err

            all_rows = _parse_alpaca_daily_bars(raw_bars)
            _bulk_insert_daily_bars(symbol, all_rows)
            with _bars_cache_lock:
                daily_checked_cache[symbol] = True
            cache_source = "alpaca"
        elif db_rows[-1][0] < target_day and not already_checked:
            # Incremental append: fetch only dates newer than latest stored bar_date
            gap_start = db_rows[-1][0] + timedelta(days=1)
            try:
                raw_bars, used_feed = _fetch_bars_from_alpaca(
                    symbol=symbol,
                    timeframe=TimeFrame.Day,
                    start=gap_start,
                    end=end_dt,
                    limit=1000,
                    preferred_feed=DataFeed.SIP,
                )
                new_rows = [row for row in _parse_alpaca_daily_bars(raw_bars) if row[0] > db_rows[-1][0]]
                if new_rows:
                    _bulk_insert_daily_bars(symbol, new_rows)
                    merged = {d: (c, v) for d, c, v in db_rows}
                    for d, c, v in new_rows:
                        merged[d] = (c, v)
                    all_rows = [(d, merged[d][0], merged[d][1]) for d in sorted(merged)]
                    cache_source = "alpaca"
                with _bars_cache_lock:
                    daily_checked_cache[symbol] = True
            except (APIError, RequestException):
                # Serve existing DB rows as stale rather than breaking the chart
                is_stale = True
                cache_source = "db"

        if not is_stale:
            with _bars_cache_lock:
                daily_hot_cache[symbol] = {"rows": all_rows, "feed": used_feed}

        return {
            "symbol": symbol,
            "range": range_key,
            "feed": used_feed,
            "cache_source": cache_source,
            "is_delayed": True,
            "is_stale": is_stale,
            "volume_note": _volume_note_for(used_feed),
            "bars": _slice_daily_bars(all_rows, range_key),
        }


def get_historical_bars(symbol: str, range_key: str) -> dict:
    """Fetch price + volume bars for one of the 5 fixed ranges using hybrid RAM + DB caching."""
    symbol = symbol.upper()
    if range_key in ("1D", "1W"):
        return _get_intraday_bars(symbol, range_key)
    return _get_daily_bars(symbol, range_key)


def refresh_symbol_daily_bars(symbol: str) -> list[tuple[date, float, int]]:
    """Wipe and re-fetch a ticker's 5Y split-adjusted daily bars (for post-split cache invalidation)."""
    symbol = symbol.upper()
    with _get_bucket_lock(symbol, "DAILY"):
        with SessionLocal() as db:
            db.query(models.DailyBar).filter(models.DailyBar.symbol == symbol).delete()
            db.commit()
        with _bars_cache_lock:
            daily_hot_cache.pop(symbol, None)
            daily_checked_cache.pop(symbol, None)
        with _quote_cache_lock:
            _adv_dollar_volume_cache.pop(symbol, None)

        now_utc = datetime.now(timezone.utc)
        start_day = now_utc.astimezone(NEW_YORK).date() - timedelta(days=DAILY_RANGE_DAYS["5Y"])
        end_dt = now_utc - timedelta(minutes=16)
        raw_bars, used_feed = _fetch_bars_from_alpaca(
            symbol=symbol,
            timeframe=TimeFrame.Day,
            start=start_day,
            end=end_dt,
            limit=2000,
            preferred_feed=DataFeed.SIP,
        )
        rows = _parse_alpaca_daily_bars(raw_bars)
        _bulk_insert_daily_bars(symbol, rows)
        with _bars_cache_lock:
            daily_hot_cache[symbol] = {"rows": rows, "feed": used_feed}
            daily_checked_cache[symbol] = True
        return rows


# ---------- Unadjusted daily closes (Dashboard equity curve and daily P/L) ----------
#
# RAW closes on purpose: members' SPLIT transactions already change their share count on the ex-date,
# so raw shares x raw closes is right on both sides of a split. Split-adjusted closes would count it twice.

BENCHMARK_SYMBOL = "SPY"
raw_history_cache: TTLCache = TTLCache(maxsize=200, ttl=1800)
_raw_history_stale_cache: LRUCache = LRUCache(maxsize=200)
previous_close_cache: TTLCache = TTLCache(maxsize=200, ttl=600)
spy_closes_cache: TTLCache = TTLCache(maxsize=4, ttl=21600)  # 6 hours; completed daily closes don't change intraday
_spy_closes_stale: dict[str, dict[date, float]] = {}


def get_spy_daily_closes(symbol: str = BENCHMARK_SYMBOL) -> dict[date, float] | None:
    """Return {ET trading date: daily close} for SPY, backed by daily_bars DB + 6-hour RAM cache.

    Reuses `_get_daily_bars` so there are zero duplicate Alpaca calls with the Trade chart / DB cache.
    Returns stale data or None if Alpaca is unavailable on cold start so /leaderboard degrades cleanly.
    """
    sym = symbol.upper()
    now_utc = datetime.now(timezone.utc)
    now_et = now_utc.astimezone(NEW_YORK)
    settled = now_et.weekday() < 5 and now_et.time() >= DAILY_SETTLE_TIME_ET
    cache_key = (sym, now_et.date(), settled)

    with _bars_cache_lock:
        cached = spy_closes_cache.get(cache_key)
    if cached is not None:
        return cached

    with _get_bucket_lock(sym, "SPY_CLOSES"):
        with _bars_cache_lock:
            cached = spy_closes_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            bundle = _get_daily_bars(sym, "5Y")
        except (HTTPException, APIError, RequestException):
            logger.warning("Could not fetch %s daily closes for leaderboard benchmark", sym)
            with _bars_cache_lock:
                return _spy_closes_stale.get(sym)

        raw_map: dict[date, float] = {}
        for bar in bundle.get("bars", []):
            raw_time = bar.get("time")
            if isinstance(raw_time, str):
                raw_map[date.fromisoformat(raw_time)] = float(bar["close"])

        settled_days = set(completed_trading_days(sorted(raw_map), now_utc))
        closes = {day: price for day, price in raw_map.items() if day in settled_days}
        if not closes:
            with _bars_cache_lock:
                return _spy_closes_stale.get(sym)

        with _bars_cache_lock:
            spy_closes_cache[cache_key] = closes
            _spy_closes_stale[sym] = closes
        return closes


def _parse_daily_closes(barset, symbols: list[str]) -> dict[str, dict[date, float]]:
    """{symbol: {New York trading date: close}}. Symbols Alpaca has no bars for get an empty dict."""
    return {
        symbol: {
            _to_utc(bar.timestamp).astimezone(NEW_YORK).date(): float(bar.close)
            for bar in _extract_symbol_bars(barset, symbol)
        }
        for symbol in symbols
    }


def completed_trading_days(trading_dates: list[date], now_utc: datetime) -> list[date]:
    """Trading dates whose close is final: every day before today, plus today once it has settled (16:16 ET)."""
    now_et = now_utc.astimezone(NEW_YORK)
    today = now_et.date()
    settled = now_et.weekday() < 5 and now_et.time() >= DAILY_SETTLE_TIME_ET
    return [day for day in trading_dates if day < today or (day == today and settled)]


def current_and_previous_sessions(trading_dates: list[date], now_utc: datetime) -> tuple[date | None, date | None]:
    """(session live prices belong to, the session before it).

    Today counts once Alpaca has a bar for it. Otherwise (weekend, holiday, before the open) live prices are
    still the last session's, so its change is measured against the session before that.
    """
    today = now_utc.astimezone(NEW_YORK).date()
    past = [day for day in trading_dates if day < today]
    if today in trading_dates:
        return today, (past[-1] if past else None)
    if len(past) < 2:
        return (past[-1] if past else None), None
    return past[-1], past[-2]


def get_raw_close_history(symbols: list[str], start_day: date) -> dict:
    """Unadjusted daily closes for every symbol from start_day to now, in ONE batched Alpaca call.

    Cached for 30 minutes. The key includes whether today's close has settled, so crossing 16:16 ET refetches.
    If Alpaca fails, the last good answer for the same symbols is served with is_stale=True.
    """
    symbols = sorted(set(symbols))
    now_utc = datetime.now(timezone.utc)
    now_et = now_utc.astimezone(NEW_YORK)
    settled = now_et.weekday() < 5 and now_et.time() >= DAILY_SETTLE_TIME_ET
    key = (tuple(symbols), start_day, now_et.date(), settled)
    stale_key = (tuple(symbols), start_day)

    def answer(entry, cache_source, is_stale):
        return {"closes": entry["closes"], "feed": entry["feed"], "cache_source": cache_source, "is_stale": is_stale}

    with _bars_cache_lock:
        cached = raw_history_cache.get(key)
    if cached is not None:
        return answer(cached, "ram", False)

    with _get_bucket_lock("|".join(symbols) + f"@{start_day}", "RAW_HISTORY"):
        with _bars_cache_lock:
            cached = raw_history_cache.get(key)
        if cached is not None:
            return answer(cached, "ram", False)

        fetch_start = start_day - timedelta(days=5)  # never after `end`, even for someone who joined today
        days = (now_et.date() - fetch_start).days + 10
        try:
            barset, feed = _request_bars(
                symbols,
                TimeFrame.Day,
                start=fetch_start,
                end=now_utc - timedelta(minutes=16),
                limit=len(symbols) * days,  # explicit: every symbol's bars fit, so no surprise extra pages
                preferred_feed=DataFeed.SIP,
                adjustment=Adjustment.RAW,
            )
        except (APIError, RequestException) as err:
            with _bars_cache_lock:
                stale = _raw_history_stale_cache.get(stale_key)
            if stale is not None:
                return answer(stale, "ram", True)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not fetch historical prices from the market data provider. Try again shortly.",
            ) from err

        entry = {"closes": _parse_daily_closes(barset, symbols), "feed": feed}
        with _bars_cache_lock:
            raw_history_cache[key] = entry
            _raw_history_stale_cache[stale_key] = entry
        return answer(entry, "alpaca", False)


def _fetch_recent_daily_bars(symbols: list[str]) -> dict[str, dict[date, float]]:
    """Unadjusted daily closes for the last two weeks, in ONE batched Alpaca call."""
    now_utc = datetime.now(timezone.utc)
    barset, _feed = _request_bars(
        symbols,
        TimeFrame.Day,
        start=now_utc - timedelta(days=14),
        end=now_utc - timedelta(minutes=16),
        limit=len(symbols) * 16,
        preferred_feed=DataFeed.SIP,
        adjustment=Adjustment.RAW,
    )
    return _parse_daily_closes(barset, symbols)


def get_previous_session_closes(symbols: list[str]) -> dict | None:
    """Each symbol's unadjusted close at the end of the previous session, for the Daily P/L card.

    Returns {"current_session", "previous_session", "closes": {symbol: close}}, or None if Alpaca can't say.
    A symbol with no bar that day (e.g. halted) uses its last close before it. Cached for 10 minutes.
    """
    wanted = sorted(set(symbols) | {BENCHMARK_SYMBOL})  # SPY trades every session, so it defines the calendar
    now_utc = datetime.now(timezone.utc)
    now_et = now_utc.astimezone(NEW_YORK)
    key = (tuple(wanted), now_et.date(), now_et.weekday() < 5 and now_et.time() >= MARKET_OPEN_ET)

    with _bars_cache_lock:
        cached = previous_close_cache.get(key)
    if cached is not None:
        return cached

    try:
        closes = _fetch_recent_daily_bars(wanted)
    except (APIError, RequestException):
        return None

    current, previous = current_and_previous_sessions(sorted(closes.get(BENCHMARK_SYMBOL, {})), now_utc)
    if previous is None:
        return None
    previous_closes = {}
    for symbol in symbols:
        earlier = [day for day in closes.get(symbol, {}) if day <= previous]
        if earlier:
            previous_closes[symbol] = closes[symbol][max(earlier)]

    result = {"current_session": current, "previous_session": previous, "closes": previous_closes}
    with _bars_cache_lock:
        previous_close_cache[key] = result
    return result


def get_cached_latest_prices(symbols: list[str]) -> dict[str, float] | None:
    """Last trade prices already fetched by /portfolio (no new Alpaca call). None if any symbol isn't cached."""
    with _bars_cache_lock:
        cached = {symbol.upper(): _latest_price_cache.get(symbol.upper()) for symbol in symbols}
    if any(price is None for price in cached.values()):
        return None
    return cached


# ---------- Market news (Alpaca News API + shared 3-minute TTL cache) ----------

MAX_HOLDINGS_NEWS_SYMBOLS = 15
_HTML_TAG_RE = re.compile(r"</?[A-Za-z!][^>]*>")
_WHITESPACE_RE = re.compile(r"\s+")
_IMAGE_SIZE_PRIORITY = {"thumb": 0, "small": 1, "large": 2}

_news_cache_lock = threading.RLock()
news_cache: TTLCache = TTLCache(maxsize=100, ttl=180)
_news_stale_cache: LRUCache = LRUCache(maxsize=50)

_news_inflight_guard = threading.Lock()
_news_inflight_locks: dict[tuple, threading.Lock] = {}


def _get_news_lock(cache_key: tuple) -> threading.Lock:
    with _news_inflight_guard:
        lock = _news_inflight_locks.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _news_inflight_locks[cache_key] = lock
        return lock


def clear_news_caches() -> None:
    """Clear shared market news caches (used by tests)."""
    with _news_cache_lock:
        news_cache.clear()
        _news_stale_cache.clear()


def _iso_utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_iso_utc(value) -> str:
    if isinstance(value, datetime):
        dt_utc = value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            dt_utc = parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return raw
    return _iso_utc_now()


def _field(obj, name: str, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _sanitize_news_text(raw: str | None) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(str(raw))
    stripped = _HTML_TAG_RE.sub(" ", unescaped)
    return _WHITESPACE_RE.sub(" ", html.unescape(stripped)).strip()


def _safe_http_url(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if cleaned.startswith(("https://", "http://")):
        return cleaned
    return None


def _pick_thumbnail_url(images) -> str | None:
    if not images:
        return None
    candidates: list[tuple[int, str]] = []
    for img in images:
        url = _safe_http_url(_field(img, "url"))
        if not url:
            continue
        raw_size = _field(img, "size", "")
        size_str = getattr(raw_size, "value", raw_size)
        rank = _IMAGE_SIZE_PRIORITY.get(str(size_str).lower(), 3)
        candidates.append((rank, url))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def _extract_raw_articles(news_set) -> list:
    if hasattr(news_set, "data") and isinstance(news_set.data, dict):
        return list(news_set.data.get("news", []))
    if isinstance(news_set, dict):
        return list(news_set.get("news", []))
    return list(news_set)


def _normalize_article(item, us_listed_set: frozenset[str]) -> dict:
    raw_symbols = _field(item, "symbols") or []
    symbols = list(
        dict.fromkeys(
            sym.strip().upper()
            for sym in raw_symbols
            if isinstance(sym, str) and sym.strip()
        )
    )
    return {
        "id": _field(item, "id", ""),
        "headline": _sanitize_news_text(_field(item, "headline")),
        "summary": _sanitize_news_text(_field(item, "summary")),
        "source": _sanitize_news_text(_field(item, "source")),
        "author": _sanitize_news_text(_field(item, "author")),
        "url": _safe_http_url(_field(item, "url")) or "",
        "image_url": _pick_thumbnail_url(_field(item, "images")),
        "symbols": symbols,
        "us_listed_symbols": [sym for sym in symbols if sym in us_listed_set],
        "created_at": _format_iso_utc(_field(item, "created_at")),
    }


def get_top_held_symbols(user_id: str, max_symbols: int = MAX_HOLDINGS_NEWS_SYMBOLS) -> list[str]:
    """Return the user's top active ticker symbols by estimated value, closing the DB session immediately."""
    with SessionLocal() as db:
        rows = (
            db.query(models.Portfolio.symbol, models.Portfolio.quantity, models.Portfolio.average_buy_price)
            .filter(models.Portfolio.user_id == user_id)
            .all()
        )

    scored: list[tuple[float, str]] = []
    with _bars_cache_lock:
        price_snapshot = dict(_latest_price_cache)

    for symbol, quantity, avg_buy_price in rows:
        qty = float(quantity)
        if qty <= 0:
            continue
        sym = symbol.upper()
        unit_price = price_snapshot.get(sym, float(avg_buy_price))
        scored.append((qty * unit_price, sym))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [sym for _, sym in scored[:max_symbols]]


def get_market_news(
    scope: str = "all",
    symbols: list[str] | None = None,
    limit: int = 25,
) -> dict:
    """Fetch sanitized market news from Alpaca with a shared 3-minute TTL cache and stale fallback."""
    clamped_limit = max(1, min(int(limit), 50))
    unique_symbols = sorted({s.strip().upper() for s in (symbols or []) if s and s.strip()})

    if scope == "holdings" and not unique_symbols:
        return {
            "scope": "holdings",
            "applied_symbols": [],
            "cache_source": "none",
            "is_stale": False,
            "fetched_at": _iso_utc_now(),
            "articles": [],
        }

    if unique_symbols:
        symbols_csv = ",".join(unique_symbols)
        cache_key: tuple = ("symbols", symbols_csv, clamped_limit)
    else:
        symbols_csv = None
        cache_key = ("all", clamped_limit)

    with _news_cache_lock:
        cached = news_cache.get(cache_key)
    if cached is not None:
        return {
            "scope": scope,
            "applied_symbols": unique_symbols,
            "cache_source": "ram",
            "is_stale": False,
            "fetched_at": cached["fetched_at"],
            "articles": cached["articles"],
        }

    with _get_news_lock(cache_key):
        with _news_cache_lock:
            cached = news_cache.get(cache_key)
        if cached is not None:
            return {
                "scope": scope,
                "applied_symbols": unique_symbols,
                "cache_source": "ram",
                "is_stale": False,
                "fetched_at": cached["fetched_at"],
                "articles": cached["articles"],
            }

        req_kwargs: dict = {
            "limit": clamped_limit,
            "sort": "desc",
            "include_content": False,
        }
        if symbols_csv is not None:
            req_kwargs["symbols"] = symbols_csv

        try:
            news_set = news_client.get_news(NewsRequest(**req_kwargs))
        except (APIError, RequestException) as err:
            with _news_cache_lock:
                stale = _news_stale_cache.get(cache_key)
            if stale is not None:
                return {
                    "scope": scope,
                    "applied_symbols": unique_symbols,
                    "cache_source": "ram",
                    "is_stale": True,
                    "fetched_at": stale["fetched_at"],
                    "articles": stale["articles"],
                }
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not fetch market news from the data provider. Try again shortly.",
            ) from err

        us_listed_set = get_us_listed_symbols()
        articles = [_normalize_article(item, us_listed_set) for item in _extract_raw_articles(news_set)]
        entry = {"articles": articles, "fetched_at": _iso_utc_now()}
        with _news_cache_lock:
            news_cache[cache_key] = entry
            _news_stale_cache[cache_key] = entry

        return {
            "scope": scope,
            "applied_symbols": unique_symbols,
            "cache_source": "alpaca",
            "is_stale": False,
            "fetched_at": entry["fetched_at"],
            "articles": articles,
        }



# ---------- Market screener (Most Active & Top Movers + shared 2-minute TTL cache) ----------

SCREENER_SESSION_NOTE = "Resets at US market open; shows prior session movers before open."

_screener_cache_lock = threading.RLock()
screener_cache: TTLCache = TTLCache(maxsize=20, ttl=120)
_screener_stale_cache: LRUCache = LRUCache(maxsize=20)

_screener_inflight_guard = threading.Lock()
_screener_inflight_locks: dict[tuple, threading.Lock] = {}


def _get_screener_lock(cache_key: tuple) -> threading.Lock:
    with _screener_inflight_guard:
        lock = _screener_inflight_locks.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _screener_inflight_locks[cache_key] = lock
        return lock


def clear_screener_caches() -> None:
    """Clear shared market screener caches (used by tests)."""
    with _screener_cache_lock:
        screener_cache.clear()
        _screener_stale_cache.clear()


def _to_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_low_price_or_warrant(symbol: str, price: float | None) -> bool:
    if price is not None and price < 1.0:
        return True
    if symbol.endswith((".WS", ".WT")):
        return True
    if len(symbol) > 4 and symbol[-1] in ("W", "R", "U"):
        return True
    return False


def _fetch_snapshots_best_effort(symbols: list[str]) -> dict:
    """Fetch snapshots for a batch of symbols in ONE Alpaca call, falling back SIP -> IEX.

    Returns {} on failure so screener lists degrade gracefully instead of failing.
    """
    unique_symbols = list(dict.fromkeys(sym for sym in symbols if sym))
    if not unique_symbols:
        return {}

    preferred_feed = _parse_feed(ALPACA_DATA_FEED)
    feeds_to_try = [preferred_feed]
    if preferred_feed == DataFeed.SIP:
        feeds_to_try.append(DataFeed.IEX)

    for index, feed in enumerate(feeds_to_try):
        try:
            req = StockSnapshotRequest(symbol_or_symbols=unique_symbols, feed=feed)
            result = stock_data_client.get_stock_snapshot(req)
            return result if isinstance(result, dict) else {}
        except APIError:
            if index == len(feeds_to_try) - 1:
                logger.warning("Snapshot enrichment failed for %d screener symbols", len(unique_symbols))
                return {}
        except RequestException:
            logger.warning("Snapshot enrichment network error for %d screener symbols", len(unique_symbols))
            return {}
    return {}


def _extract_snapshot_metrics(snapshot) -> dict:
    if snapshot is None:
        return {"price": None, "prev_close": None, "change": None, "percent_change": None, "volume": None, "trade_count": None}

    latest_trade = _field(snapshot, "latest_trade")
    daily_bar = _field(snapshot, "daily_bar")
    prev_bar = _field(snapshot, "previous_daily_bar")

    price = _to_float(_field(latest_trade, "price")) if latest_trade is not None else None
    if price is None and daily_bar is not None:
        price = _to_float(_field(daily_bar, "close"))
    prev_close = _to_float(_field(prev_bar, "close")) if prev_bar is not None else None

    change = None
    percent_change = None
    if price is not None and prev_close is not None and prev_close > 0:
        change = round(price - prev_close, 4)
        percent_change = round(((price - prev_close) / prev_close) * 100.0, 2)

    return {
        "price": round(price, 4) if price is not None else None,
        "prev_close": round(prev_close, 4) if prev_close is not None else None,
        "change": change,
        "percent_change": percent_change,
        "volume": _to_int(_field(daily_bar, "volume")) if daily_bar is not None else None,
        "trade_count": _to_int(_field(daily_bar, "trade_count")) if daily_bar is not None else None,
    }


def _build_screener_item(
    rank: int,
    symbol: str,
    *,
    price: float | None,
    change: float | None,
    percent_change: float | None,
    prev_close: float | None,
    volume: int | None,
    trade_count: int | None,
    us_listed_set: frozenset[str],
) -> dict:
    sym = symbol.strip().upper()
    is_us_listed = sym in us_listed_set
    company_name = _company_names.get(sym) or None
    return {
        "rank": rank,
        "symbol": sym,
        "company_name": company_name,
        "price": price,
        "change": change,
        "percent_change": percent_change,
        "prev_close": prev_close,
        "volume": volume,
        "trade_count": trade_count,
        "is_us_listed": is_us_listed,
        "is_tradable": is_us_listed,
        "is_low_price_or_warrant": _is_low_price_or_warrant(sym, price),
    }


def _format_screener_response(view: str, by: str | None, entry: dict, cache_source: str, is_stale: bool) -> dict:
    items = entry["items"] if view == "actives" else entry[view]
    return {
        "view": view,
        "by": by if view == "actives" else None,
        "last_updated": entry["last_updated"],
        "cache_source": cache_source,
        "is_stale": is_stale,
        "session_note": SCREENER_SESSION_NOTE,
        "items": items,
    }


def get_market_screener(
    view: str = "actives",
    by: str = "volume",
    top: int = 25,
) -> dict:
    """Fetch Most Active or Top Movers (Gainers/Losers) from Alpaca with a shared 2-minute TTL cache."""
    clamped_top = max(1, min(int(top), 50))
    if view == "actives":
        cache_key: tuple = ("actives", by, clamped_top)
    else:
        cache_key = ("movers", clamped_top)

    with _screener_cache_lock:
        cached = screener_cache.get(cache_key)
    if cached is not None:
        return _format_screener_response(view, by, cached, "ram", False)

    with _get_screener_lock(cache_key):
        with _screener_cache_lock:
            cached = screener_cache.get(cache_key)
        if cached is not None:
            return _format_screener_response(view, by, cached, "ram", False)

        try:
            if view == "actives":
                by_enum = MostActivesBy.TRADES if by == "trades" else MostActivesBy.VOLUME
                raw_resp = screener_client.get_most_actives(
                    MostActivesRequest(by=by_enum, top=clamped_top)
                )
            else:
                raw_resp = screener_client.get_market_movers(
                    MarketMoversRequest(top=clamped_top, market_type=MarketType.STOCKS)
                )
        except APIError as err:
            if getattr(err, "status_code", None) == 403:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Alpaca Market Screener is not available on the current market data subscription plan.",
                ) from err
            with _screener_cache_lock:
                stale = _screener_stale_cache.get(cache_key)
            if stale is not None:
                return _format_screener_response(view, by, stale, "ram", True)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not fetch market screener data from the market data provider. Try again shortly.",
            ) from err
        except RequestException as err:
            with _screener_cache_lock:
                stale = _screener_stale_cache.get(cache_key)
            if stale is not None:
                return _format_screener_response(view, by, stale, "ram", True)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not fetch market screener data from the market data provider. Try again shortly.",
            ) from err

        last_updated = _format_iso_utc(_field(raw_resp, "last_updated"))
        us_listed_set = get_us_listed_symbols()

        if view == "actives":
            raw_actives = list(_field(raw_resp, "most_actives") or [])
            symbols = [str(_field(row, "symbol", "")).strip().upper() for row in raw_actives if _field(row, "symbol")]
            snapshots = _fetch_snapshots_best_effort(symbols)
            items = []
            for rank, row in enumerate(raw_actives, start=1):
                sym = str(_field(row, "symbol", "")).strip().upper()
                if not sym:
                    continue
                metrics = _extract_snapshot_metrics(snapshots.get(sym))
                items.append(
                    _build_screener_item(
                        rank,
                        sym,
                        price=metrics["price"],
                        change=metrics["change"],
                        percent_change=metrics["percent_change"],
                        prev_close=metrics["prev_close"],
                        volume=_to_int(_field(row, "volume")),
                        trade_count=_to_int(_field(row, "trade_count")),
                        us_listed_set=us_listed_set,
                    )
                )
            entry = {"items": items, "last_updated": last_updated}
        else:
            raw_gainers = list(_field(raw_resp, "gainers") or [])
            raw_losers = list(_field(raw_resp, "losers") or [])
            all_symbols = [
                str(_field(row, "symbol", "")).strip().upper()
                for row in raw_gainers + raw_losers
                if _field(row, "symbol")
            ]
            snapshots = _fetch_snapshots_best_effort(all_symbols)

            def _normalize_movers(raw_rows: list) -> list[dict]:
                normalized = []
                for rank, row in enumerate(raw_rows, start=1):
                    sym = str(_field(row, "symbol", "")).strip().upper()
                    if not sym:
                        continue
                    metrics = _extract_snapshot_metrics(snapshots.get(sym))
                    price = _to_float(_field(row, "price"))
                    change = _to_float(_field(row, "change"))
                    pct = _to_float(_field(row, "percent_change"))
                    normalized.append(
                        _build_screener_item(
                            rank,
                            sym,
                            price=round(price, 4) if price is not None else metrics["price"],
                            change=round(change, 4) if change is not None else metrics["change"],
                            percent_change=round(pct, 2) if pct is not None else metrics["percent_change"],
                            prev_close=metrics["prev_close"],
                            volume=metrics["volume"],
                            trade_count=metrics["trade_count"],
                            us_listed_set=us_listed_set,
                        )
                    )
                return normalized

            entry = {
                "gainers": _normalize_movers(raw_gainers),
                "losers": _normalize_movers(raw_losers),
                "last_updated": last_updated,
            }

        with _screener_cache_lock:
            screener_cache[cache_key] = entry
            _screener_stale_cache[cache_key] = entry

        return _format_screener_response(view, by, entry, "alpaca", False)
