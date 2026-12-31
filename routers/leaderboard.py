"""Society leaderboard with synthetic S&P 500 (SPY) benchmark, per-analyst alpha, and shared caching."""
import logging
import threading
import time
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal

from alpaca.common.exceptions import APIError
from cachetools import LRUCache, TTLCache
from fastapi import APIRouter, Depends, HTTPException, Query
from requests.exceptions import RequestException

import config
import models
import schemas
from config import STARTING_CASH
from database import SessionLocal
from dependencies import get_current_user_id
from market_data import (
    BENCHMARK_SYMBOL,
    NEW_YORK,
    get_batched_latest_prices,
    get_spy_daily_closes,
)
from money import round_money
from portfolio_history import to_et_date
from valuation import pending_dividend_totals

router = APIRouter(prefix="/leaderboard", tags=["Society"])
logger = logging.getLogger(__name__)

LEADERBOARD_CACHE_TTL_SECONDS = 120
LEADERBOARD_REFRESH_COOLDOWN_SECONDS = 30
BENCHMARK_DISPLAY_NAME = "S&P 500 (Buy & Hold)"
BENCHMARK_METHODOLOGY_NOTE = (
    "SPY price return · $10,000 start from cohort start; "
    "per-analyst alpha measured from each analyst's join date."
)

_leaderboard_cache_lock = threading.RLock()
leaderboard_cache: TTLCache = TTLCache(maxsize=16, ttl=LEADERBOARD_CACHE_TTL_SECONDS)
_leaderboard_stale_cache: LRUCache = LRUCache(maxsize=16)
_last_live_fetch_at: dict[str, float] = {}

_inflight_guard = threading.Lock()
_inflight_locks: dict[str, threading.Lock] = {}


def _get_inflight_lock(cache_key: str) -> threading.Lock:
    with _inflight_guard:
        lock = _inflight_locks.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _inflight_locks[cache_key] = lock
        return lock


def clear_leaderboard_cache() -> None:
    """Clear shared leaderboard caches and refresh cooldown state (used by tests)."""
    with _leaderboard_cache_lock:
        leaderboard_cache.clear()
        _leaderboard_stale_cache.clear()
        _last_live_fetch_at.clear()


def _iso_utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first_trading_day_on_or_after(trading_days: list[date], target: date) -> date | None:
    idx = bisect_left(trading_days, target)
    if idx < len(trading_days):
        return trading_days[idx]
    return None


def _round_pct(value: Decimal) -> float:
    return float(round_money(value))


def _load_member_snapshots() -> tuple[list[dict], list[str]]:
    """Load users, holdings, and unpaid dividends in 3 minimal queries and close the DB session immediately."""
    with SessionLocal() as db:
        users = db.query(models.User).all()
        all_holdings = db.query(models.Portfolio).all()
        pending = pending_dividend_totals(db)

        holdings_by_user: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
        distinct_symbols: set[str] = set()
        for holding in all_holdings:
            qty = Decimal(str(holding.quantity))
            if qty <= 0:
                continue
            sym = holding.symbol.upper()
            holdings_by_user[holding.user_id].append((sym, qty))
            distinct_symbols.add(sym)

        snapshots = [
            {
                "id": user.id,
                "username": user.username,
                "cash_balance": Decimal(str(user.cash_balance)),
                "created_at": user.created_at,
                "holdings": holdings_by_user.get(user.id, []),
                "pending_dividends": Decimal(str(pending.get(user.id, 0.0))),
            }
            for user in users
        ]
    return snapshots, sorted(distinct_symbols)


def _compute_leaderboard_payload() -> dict:
    """Compute human standings, synthetic SPY benchmark row, and per-analyst alpha."""
    # 1. Short DB read — session is closed before any Alpaca HTTP request
    member_snapshots, held_symbols = _load_member_snapshots()
    today_et = datetime.now(NEW_YORK).date()

    # 2. Single batched live-price fetch for all open symbols + SPY (reuses warm cache entries)
    fetch_symbols = sorted(set(held_symbols) | {BENCHMARK_SYMBOL})
    prices = get_batched_latest_prices(fetch_symbols, optional_symbols={BENCHMARK_SYMBOL})

    # 3. Cached SPY historical daily closes (Postgres daily_bars + 6h RAM cache; None on cold-start outage)
    spy_closes = get_spy_daily_closes(BENCHMARK_SYMBOL)
    trading_days = sorted(spy_closes) if spy_closes else []

    spy_live_price = prices.get(BENCHMARK_SYMBOL)
    if spy_live_price is not None and spy_live_price > 0:
        spy_current_price: Decimal | None = Decimal(str(spy_live_price))
    elif trading_days and spy_closes:
        spy_current_price = Decimal(str(spy_closes[trading_days[-1]]))
    else:
        spy_current_price = None

    has_spy_benchmark = bool(trading_days and spy_closes and spy_current_price is not None and spy_current_price > 0)

    # 4. Evaluate every human analyst using Decimal math internally
    human_rows: list[dict] = []
    join_dates: list[date] = []
    for member in member_snapshots:
        holdings_val = sum(
            (qty * Decimal(str(prices[sym])) for sym, qty in member["holdings"]),
            Decimal("0"),
        )
        equity_dec = round_money(member["cash_balance"] + holdings_val + member["pending_dividends"])
        return_pct_dec = ((equity_dec - STARTING_CASH) / STARTING_CASH) * Decimal("100")

        join_date = to_et_date(member["created_at"]) if member["created_at"] is not None else today_et
        join_dates.append(join_date)

        spy_return_pct: float | None = None
        alpha_pct: float | None = None
        is_beating: bool | None = None

        if has_spy_benchmark and spy_closes is not None and spy_current_price is not None:
            join_trading_day = _first_trading_day_on_or_after(trading_days, join_date)
            if join_trading_day is None:
                # Joined today before market close or on a weekend with no subsequent trading session yet
                spy_ret_dec = Decimal("0.00")
            else:
                spy_join_price = Decimal(str(spy_closes[join_trading_day]))
                if spy_join_price > 0:
                    spy_ret_dec = ((spy_current_price / spy_join_price) - Decimal("1")) * Decimal("100")
                else:
                    spy_ret_dec = Decimal("0.00")

            alpha_dec = return_pct_dec - spy_ret_dec
            spy_return_pct = _round_pct(spy_ret_dec)
            alpha_pct = _round_pct(alpha_dec)
            is_beating = alpha_dec > Decimal("0")

        human_rows.append({
            "user_id": member["id"],
            "username": member["username"],
            "total_equity": float(equity_dec),
            "return_percent": _round_pct(return_pct_dec),
            "is_benchmark": False,
            "benchmark_symbol": None,
            "spy_return_since_join_pct": spy_return_pct,
            "alpha_vs_sp500_pct": alpha_pct,
            "is_beating_sp500": is_beating,
            "join_date": join_date.isoformat(),
        })

    # 5. Sort human analysts and assign sequential ranks (ties share rank: 1, 2, 2, 4)
    human_rows.sort(key=lambda row: (-row["total_equity"], row["username"]))
    ranked_humans: list[dict] = []
    rank_by_user_id: dict[str, int] = {}
    for position, row in enumerate(human_rows, start=1):
        tied_with_prev = ranked_humans and ranked_humans[-1]["total_equity"] == row["total_equity"]
        rank = ranked_humans[-1]["rank"] if tied_with_prev else position
        entry = {
            "rank": rank,
            "username": row["username"],
            "total_equity": row["total_equity"],
            "return_percent": row["return_percent"],
            "is_benchmark": False,
            "benchmark_symbol": None,
            "spy_return_since_join_pct": row["spy_return_since_join_pct"],
            "alpha_vs_sp500_pct": row["alpha_vs_sp500_pct"],
            "is_beating_sp500": row["is_beating_sp500"],
            "join_date": row["join_date"],
        }
        ranked_humans.append(entry)
        rank_by_user_id[row["user_id"]] = rank

    # 6. Build the synthetic S&P 500 (Buy & Hold) row and summary anchored to cohort start
    benchmark_summary: dict | None = None
    combined_entries = list(ranked_humans)

    if has_spy_benchmark and spy_closes is not None and spy_current_price is not None and join_dates:
        cohort_anchor = config.FUND_START_DATE or min(join_dates)
        anchor_trading_day = _first_trading_day_on_or_after(trading_days, cohort_anchor)
        if anchor_trading_day is None:
            # Cohort started after the latest settled SPY bar: anchor to starting cash with 0.00% return
            anchor_label = cohort_anchor.isoformat()
            bench_value_dec = round_money(STARTING_CASH)
            bench_return_dec = Decimal("0.00")
            bench_return_pct_dec = Decimal("0.00")
        else:
            anchor_label = anchor_trading_day.isoformat()
            spy_start_price = Decimal(str(spy_closes[anchor_trading_day]))
            spy_shares = STARTING_CASH / spy_start_price
            bench_value_dec = round_money(spy_shares * spy_current_price)
            bench_return_dec = round_money(bench_value_dec - STARTING_CASH)
            bench_return_pct_dec = (bench_return_dec / STARTING_CASH) * Decimal("100")

        bench_return_pct = _round_pct(bench_return_pct_dec)
        benchmark_entry = {
            "rank": None,
            "username": BENCHMARK_DISPLAY_NAME,
            "total_equity": float(bench_value_dec),
            "return_percent": bench_return_pct,
            "is_benchmark": True,
            "benchmark_symbol": BENCHMARK_SYMBOL,
            "spy_return_since_join_pct": bench_return_pct,
            "alpha_vs_sp500_pct": 0.0,
            "is_beating_sp500": None,
            "join_date": anchor_label,
        }

        combined_entries.append(benchmark_entry)
        combined_entries.sort(
            key=lambda entry: (-entry["total_equity"], entry["is_benchmark"], entry["username"])
        )

        total_analysts = len(ranked_humans)
        analysts_beating = sum(1 for row in ranked_humans if row["is_beating_sp500"] is True)
        beating_pct = round((analysts_beating / total_analysts) * 100.0, 1) if total_analysts > 0 else 0.0
        benchmark_summary = {
            "symbol": BENCHMARK_SYMBOL,
            "name": BENCHMARK_DISPLAY_NAME,
            "anchor_date": anchor_label,
            "starting_cash": float(STARTING_CASH),
            "current_value": float(bench_value_dec),
            "total_return": float(bench_return_dec),
            "total_return_pct": bench_return_pct,
            "analysts_beating_count": analysts_beating,
            "total_analysts": total_analysts,
            "beating_pct": beating_pct,
            "methodology_note": BENCHMARK_METHODOLOGY_NOTE,
        }

    return {
        "total_members": len(ranked_humans),
        "rank_by_user_id": rank_by_user_id,
        "benchmark_summary": benchmark_summary,
        "entries": combined_entries,
        "cached_at": _iso_utc_now(),
    }


def _format_response(payload: dict, user_id: str, limit: int, cache_source: str, is_stale: bool) -> dict:
    return {
        "my_rank": payload["rank_by_user_id"][user_id],
        "total_members": payload["total_members"],
        "cache_source": cache_source,
        "is_stale": is_stale,
        "cached_at": payload["cached_at"],
        "benchmark_summary": payload["benchmark_summary"],
        "entries": payload["entries"][:limit],
    }


def _get_shared_leaderboard(user_id: str, limit: int, force: bool = False) -> dict:
    cache_key = "all"

    def _can_use_cached(cached: dict | None) -> bool:
        if cached is None or user_id not in cached["rank_by_user_id"]:
            return False
        if not force:
            return True
        last_live = _last_live_fetch_at.get(cache_key)
        return last_live is not None and (time.monotonic() - last_live) < LEADERBOARD_REFRESH_COOLDOWN_SECONDS

    with _leaderboard_cache_lock:
        cached = leaderboard_cache.get(cache_key)
        if _can_use_cached(cached):
            return _format_response(cached, user_id, limit, "ram", False)

    # Single-flight coalescing: concurrent cold misses share ONE DB read and ONE Alpaca fetch
    with _get_inflight_lock(cache_key):
        with _leaderboard_cache_lock:
            cached = leaderboard_cache.get(cache_key)
            if _can_use_cached(cached):
                return _format_response(cached, user_id, limit, "ram", False)

        try:
            payload = _compute_leaderboard_payload()
        except (HTTPException, APIError, RequestException) as err:
            with _leaderboard_cache_lock:
                stale = _leaderboard_stale_cache.get(cache_key)
            if stale is not None and user_id in stale["rank_by_user_id"]:
                logger.warning("Serving stale leaderboard payload after market data error: %s", err)
                return _format_response(stale, user_id, limit, "stale", True)
            if isinstance(err, HTTPException):
                raise
            raise HTTPException(
                status_code=502,
                detail="Could not fetch live prices from the market data provider. Try again shortly.",
            ) from err

        with _leaderboard_cache_lock:
            leaderboard_cache[cache_key] = payload
            _leaderboard_stale_cache[cache_key] = payload
            _last_live_fetch_at[cache_key] = time.monotonic()

        return _format_response(payload, user_id, limit, "live", False)


@router.get("", response_model=schemas.LeaderboardResponse)
def get_leaderboard(
    limit: int = Query(50, ge=1, le=500),
    force: bool = Query(False),
    current_user_id: str = Depends(get_current_user_id),
):
    """Ranks every member by real-time total equity alongside a synthetic S&P 500 (SPY) benchmark."""
    return _get_shared_leaderboard(current_user_id, limit=limit, force=force)
