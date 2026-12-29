"""Daily portfolio equity curve replay (with SPY benchmark) and Daily P/L math.

Accounting note on stock splits:
Corporate actions record a `SPLIT` row in `transactions` dated at midnight ET on `ex_date` whose
`quantity` is the net shares added (negative for a reverse split). Replaying `BUY`, `SELL`, and `SPLIT`
chronologically therefore gives the exact unadjusted share count held on every historical date.
To prevent double-counting splits, historical holdings are valued against `Adjustment.RAW` (unadjusted)
daily closes from Alpaca (`get_raw_close_history`), while `SPY` benchmark returns use `SPY` closes
scaled to `STARTING_CASH` from the member's first US trading day.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import models
import schemas
from config import STARTING_CASH
from database import SessionLocal
from market_data import (
    BENCHMARK_SYMBOL,
    completed_trading_days,
    get_cached_latest_prices,
    get_raw_close_history,
)
from money import round_money, round_shares

NEW_YORK = ZoneInfo("America/New_York")


def to_et_date(moment: datetime) -> date:
    """Convert a naive-UTC or timezone-aware timestamp to its America/New_York market date."""
    ts_utc = moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)
    return ts_utc.astimezone(NEW_YORK).date()


def _pending_dividends_on(day: date, entitlements: list) -> Decimal:
    """Unpaid dividend entitlements whose ex-date has arrived by `day` and weren't paid on/before `day`."""
    total = Decimal("0.00")
    for ent in entitlements:
        if ent.ex_date > day:
            continue
        paid_day = to_et_date(ent.paid_at) if getattr(ent, "paid_at", None) is not None else None
        if paid_day is None or day < paid_day:
            total = round_money(total + Decimal(str(ent.amount)))
    return total


def _apply_transaction(
    tx,
    day: date,
    cash: Decimal,
    shares: dict[str, Decimal],
    last_known_price: dict[str, float],
    close_prices_by_symbol: dict[str, dict[date, float]],
) -> Decimal:
    symbol = tx.symbol.upper()
    qty = Decimal(str(tx.quantity))
    amount = Decimal(str(tx.total_amount))
    price = float(tx.price_per_share)
    has_bar_today = day in close_prices_by_symbol.get(symbol, {})

    if tx.order_type == "BUY":
        shares[symbol] = round_shares(shares[symbol] + qty)
        cash = round_money(cash - amount)
        if price > 0 and not has_bar_today:
            last_known_price[symbol] = price
    elif tx.order_type == "SELL":
        updated = round_shares(shares[symbol] - qty)
        if updated <= 0:
            shares.pop(symbol, None)
        else:
            shares[symbol] = updated
        cash = round_money(cash + amount)
        if price > 0 and not has_bar_today and symbol not in last_known_price:
            last_known_price[symbol] = price
    elif tx.order_type == "SPLIT":
        before = shares.get(symbol, Decimal(0))
        after = round_shares(before + qty)
        if before > 0 and after > 0 and symbol in last_known_price and not has_bar_today:
            last_known_price[symbol] = last_known_price[symbol] * float(before / after)
        if after <= 0:
            shares.pop(symbol, None)
        else:
            shares[symbol] = after
        if amount != 0:
            cash = round_money(cash + amount)
    elif tx.order_type == "DIVIDEND":
        cash = round_money(cash + amount)
    elif tx.order_type == "DEPOSIT":
        cash = round_money(cash + amount)
    elif tx.order_type == "WITHDRAWAL":
        cash = round_money(cash - abs(amount))
    return cash


def build_portfolio_history(
    user,
    transactions: list,
    close_prices_by_symbol: dict[str, dict[date, float]],
    spy_closes: dict[date, float],
    start_date: date | None = None,
    end_date: date | None = None,
    pending_dividend_rows: list | None = None,
    starting_cash: Decimal = STARTING_CASH,
) -> list[schemas.PortfolioHistoryPoint]:
    """Pure transaction replay valued at daily closes, with SPY scaled to `starting_cash` from join day."""
    entitlements = list(pending_dividend_rows or [])
    sorted_txs = sorted(
        transactions,
        key=lambda tx: (tx.timestamp, str(getattr(tx, "id", ""))),
    )

    created_at = getattr(user, "created_at", None)
    if start_date is not None:
        effective_start = start_date
    elif created_at is not None:
        effective_start = to_et_date(created_at)
    elif sorted_txs:
        effective_start = to_et_date(sorted_txs[0].timestamp)
    else:
        effective_start = end_date or datetime.now(NEW_YORK).date()

    if sorted_txs:
        earliest_tx_day = to_et_date(sorted_txs[0].timestamp)
        if earliest_tx_day < effective_start:
            effective_start = earliest_tx_day

    if end_date is not None:
        effective_end = end_date
    elif spy_closes:
        effective_end = max(spy_closes)
    else:
        effective_end = effective_start

    trading_days = sorted(day for day in spy_closes if effective_start <= day <= effective_end)
    cash = round_money(Decimal(str(starting_cash)))
    shares: dict[str, Decimal] = defaultdict(Decimal)
    last_known_price: dict[str, float] = {}

    # Seed last_known_price from any closes strictly prior to our first replayed trading day
    seed_cutoff = trading_days[0] if trading_days else effective_end
    for sym, by_day in close_prices_by_symbol.items():
        earlier = [d for d in by_day if d < seed_cutoff]
        if earlier:
            last_known_price[sym.upper()] = by_day[max(earlier)]

    # Edge case: joined on a weekend/holiday or after today's close (no completed SPY trading day in window yet)
    if not trading_days:
        baseline_day = max(effective_start, effective_end)
        for tx in sorted_txs:
            tx_day = to_et_date(tx.timestamp)
            if tx_day <= baseline_day:
                cash = _apply_transaction(tx, baseline_day, cash, shares, last_known_price, close_prices_by_symbol)
        for sym, by_day in close_prices_by_symbol.items():
            on_or_before = [d for d in by_day if d <= baseline_day]
            if on_or_before:
                last_known_price[sym.upper()] = by_day[max(on_or_before)]
        invested_val = sum(float(qty) * last_known_price.get(sym, 0.0) for sym, qty in shares.items() if qty > 0)
        pending_dec = _pending_dividends_on(baseline_day, entitlements)
        start_float = round(float(starting_cash), 2)
        return [
            schemas.PortfolioHistoryPoint(
                date=baseline_day.isoformat(),
                portfolio_value=round(float(cash) + invested_val + float(pending_dec), 2),
                cash=round(float(cash), 2),
                invested_value=round(invested_val, 2),
                pending_dividends=round(float(pending_dec), 2),
                benchmark_value=start_float,
            )
        ]

    anchor_spy = spy_closes[trading_days[0]]
    tx_index = 0
    total_txs = len(sorted_txs)
    points: list[schemas.PortfolioHistoryPoint] = []

    for day in trading_days:
        while tx_index < total_txs and to_et_date(sorted_txs[tx_index].timestamp) <= day:
            cash = _apply_transaction(
                sorted_txs[tx_index], day, cash, shares, last_known_price, close_prices_by_symbol
            )
            tx_index += 1

        for sym, by_day in close_prices_by_symbol.items():
            if day in by_day:
                last_known_price[sym.upper()] = by_day[day]

        invested_val = sum(float(qty) * last_known_price.get(sym, 0.0) for sym, qty in shares.items() if qty > 0)
        pending_dec = _pending_dividends_on(day, entitlements)
        benchmark_val = (
            float(starting_cash) * (spy_closes[day] / anchor_spy)
            if anchor_spy > 0
            else float(starting_cash)
        )
        points.append(
            schemas.PortfolioHistoryPoint(
                date=day.isoformat(),
                portfolio_value=round(float(cash) + invested_val + float(pending_dec), 2),
                cash=round(float(cash), 2),
                invested_value=round(invested_val, 2),
                pending_dividends=round(float(pending_dec), 2),
                benchmark_value=round(benchmark_val, 2),
            )
        )

    return points


def slice_history_points(
    points: list[schemas.PortfolioHistoryPoint],
    range_key: schemas.PortfolioHistoryRange,
    reference_date: date,
) -> list[schemas.PortfolioHistoryPoint]:
    """Slice full join-anchored points to the requested window without altering benchmark scaling."""
    if not points or range_key == "ALL":
        return list(points)

    if range_key == "1W":
        cutoff = reference_date - timedelta(days=7)
    elif range_key == "1M":
        cutoff = reference_date - timedelta(days=30)
    elif range_key == "3M":
        cutoff = reference_date - timedelta(days=90)
    elif range_key == "YTD":
        cutoff = date(reference_date.year, 1, 1)
    else:
        return list(points)

    cutoff_iso = cutoff.isoformat()
    sliced = [pt for pt in points if pt.date >= cutoff_iso]
    return sliced if sliced else [points[-1]]


def calculate_daily_pl(
    holdings: list,
    live_prices: dict[str, float],
    transactions: list,
    pending_dividend_rows: list,
    session_info: dict | None,
    total_equity: float,
    today_et: date | None = None,
) -> tuple[float | None, float | None]:
    """Compute today's P/L and P/L % without fabricating gains on shares bought today.

    For each symbol:
      P/L = qty_now * current_price - qty_prev * prev_close - buys_since_prev + sells_since_prev
    plus any new dividend entitlements that went ex-dividend after `previous_session`.
    """
    today_et = today_et or datetime.now(NEW_YORK).date()
    if not holdings and not any(
        tx.order_type in ("BUY", "SELL") and to_et_date(tx.timestamp) == today_et
        for tx in transactions
    ):
        return 0.0, 0.0

    if session_info is None or session_info.get("previous_session") is None:
        return None, None

    prev_session: date = session_info["previous_session"]
    prev_closes: dict[str, float] = session_info["closes"]

    current_qty: dict[str, Decimal] = {
        h.symbol.upper(): Decimal(str(h.quantity))
        for h in holdings
        if Decimal(str(h.quantity)) > 0
    }
    net_qty_delta: dict[str, Decimal] = defaultdict(Decimal)
    buy_cost: dict[str, Decimal] = defaultdict(Decimal)
    sell_proceeds: dict[str, Decimal] = defaultdict(Decimal)

    for tx in transactions:
        if to_et_date(tx.timestamp) <= prev_session:
            continue
        sym = tx.symbol.upper()
        qty = Decimal(str(tx.quantity))
        amt = Decimal(str(tx.total_amount))
        if tx.order_type == "BUY":
            net_qty_delta[sym] = round_shares(net_qty_delta[sym] + qty)
            buy_cost[sym] = round_money(buy_cost[sym] + amt)
        elif tx.order_type == "SELL":
            net_qty_delta[sym] = round_shares(net_qty_delta[sym] - qty)
            sell_proceeds[sym] = round_money(sell_proceeds[sym] + amt)
        elif tx.order_type == "SPLIT":
            net_qty_delta[sym] = round_shares(net_qty_delta[sym] + qty)

    symbols = set(current_qty) | set(net_qty_delta) | set(buy_cost) | set(sell_proceeds)
    if not symbols:
        return 0.0, 0.0

    total_pl = 0.0
    for sym in symbols:
        qty_now = current_qty.get(sym, Decimal(0))
        qty_prev = round_shares(qty_now - net_qty_delta[sym])
        if qty_prev > 0 and sym not in prev_closes:
            return None, None
        if qty_now > 0 and sym not in live_prices:
            return None, None
        val_now = float(qty_now) * live_prices.get(sym, 0.0)
        val_prev = float(qty_prev) * prev_closes.get(sym, 0.0)
        total_pl += val_now - val_prev - float(buy_cost[sym]) + float(sell_proceeds[sym])

    # Include any dividend entitlement that went ex-dividend after previous_session so ex-date price drop washes out
    for ent in pending_dividend_rows:
        if ent.ex_date > prev_session:
            total_pl += float(ent.amount)

    daily_pl = round(total_pl, 2)
    prev_total_equity = total_equity - daily_pl
    daily_pl_pct = round((daily_pl / prev_total_equity) * 100, 2) if prev_total_equity > 0 else None
    return daily_pl, daily_pl_pct


def get_user_portfolio_history(
    user_id: str,
    range_key: schemas.PortfolioHistoryRange,
    include_live: bool = True,
) -> dict:
    """Load user + transactions in a short DB session, fetch batched closes, replay, and slice."""
    # 1. Short DB read — close session BEFORE any outbound Alpaca request
    with SessionLocal() as db:
        user = db.get(models.User, user_id)
        tx_rows = (
            db.query(models.Transaction)
            .filter(models.Transaction.user_id == user_id)
            .order_by(models.Transaction.timestamp.asc(), models.Transaction.id.asc())
            .all()
        )
        holding_rows = (
            db.query(models.Portfolio)
            .filter(models.Portfolio.user_id == user_id)
            .all()
        )
        dividend_rows = (
            db.query(models.PendingDividend)
            .filter(models.PendingDividend.user_id == user_id)
            .all()
        )
        # Detach plain value snapshots so ORM instances aren't accessed after session close
        db.expunge_all()

    now_utc = datetime.now(timezone.utc)
    today_et = now_utc.astimezone(NEW_YORK).date()

    join_day = to_et_date(user.created_at) if user.created_at is not None else today_et
    if tx_rows:
        join_day = min(join_day, to_et_date(tx_rows[0].timestamp))

    traded_symbols = sorted({tx.symbol.upper() for tx in tx_rows} | {h.symbol.upper() for h in holding_rows})
    fetch_symbols = sorted(set(traded_symbols) | {BENCHMARK_SYMBOL})

    raw_bundle = get_raw_close_history(fetch_symbols, start_day=join_day)
    all_closes: dict[str, dict[date, float]] = raw_bundle["closes"]
    raw_spy = all_closes.get(BENCHMARK_SYMBOL, {})

    settled_days = set(completed_trading_days(sorted(raw_spy), now_utc))
    settled_spy = {d: price for d, price in raw_spy.items() if d in settled_days}
    settled_closes = {
        sym: {d: price for d, price in by_day.items() if d in settled_days}
        for sym, by_day in all_closes.items()
        if sym != BENCHMARK_SYMBOL
    }

    end_day = max(settled_spy) if settled_spy else today_et
    all_points = build_portfolio_history(
        user=user,
        transactions=tx_rows,
        close_prices_by_symbol=settled_closes,
        spy_closes=settled_spy,
        start_date=join_day,
        end_date=end_day,
        pending_dividend_rows=dividend_rows,
        starting_cash=STARTING_CASH,
    )

    # Optional live tail: uses ONLY already-cached live prices from /portfolio (0 extra Alpaca calls)
    if include_live:
        active_holdings = [h for h in holding_rows if Decimal(str(h.quantity)) > 0]
        held_symbols = [h.symbol.upper() for h in active_holdings]
        cached_live = {} if not held_symbols else get_cached_latest_prices(held_symbols)
        if cached_live is not None:
            live_cash = round(float(user.cash_balance), 2)
            live_invested = round(
                sum(float(h.quantity) * cached_live[h.symbol.upper()] for h in active_holdings),
                2,
            )
            live_pending = round(
                sum(float(d.amount) for d in dividend_rows if d.paid_at is None),
                2,
            )
            live_total = round(live_cash + live_invested + live_pending, 2)

            anchor_date = date.fromisoformat(all_points[0].date)
            anchor_spy = settled_spy.get(anchor_date) or (raw_spy.get(max(raw_spy)) if raw_spy else None)
            cached_spy = get_cached_latest_prices([BENCHMARK_SYMBOL])
            live_spy = (
                cached_spy[BENCHMARK_SYMBOL]
                if cached_spy is not None
                else (raw_spy[max(raw_spy)] if raw_spy else None)
            )
            if anchor_spy and live_spy and anchor_spy > 0:
                live_benchmark = round(float(STARTING_CASH) * (live_spy / anchor_spy), 2)
            else:
                live_benchmark = all_points[-1].benchmark_value

            live_point = schemas.PortfolioHistoryPoint(
                date=today_et.isoformat(),
                portfolio_value=live_total,
                cash=live_cash,
                invested_value=live_invested,
                pending_dividends=live_pending,
                benchmark_value=live_benchmark,
            )
            has_tx_today = any(to_et_date(tx.timestamp) > date.fromisoformat(all_points[-1].date) for tx in tx_rows)
            if all_points[-1].date == today_et.isoformat():
                all_points[-1] = live_point
            elif today_et.isoformat() > all_points[-1].date and (today_et.weekday() < 5 or has_tx_today):
                all_points.append(live_point)

    benchmark_start_date = all_points[0].date
    ref_day = max(today_et, date.fromisoformat(all_points[-1].date))
    sliced = slice_history_points(all_points, range_key, reference_date=ref_day)

    return {
        "range": range_key,
        "starting_cash": float(STARTING_CASH),
        "benchmark_symbol": BENCHMARK_SYMBOL,
        "benchmark_start_date": benchmark_start_date,
        "cache_source": raw_bundle["cache_source"],
        "is_stale": raw_bundle["is_stale"],
        "feed_note": f"Daily closes via Alpaca ({BENCHMARK_SYMBOL} scaled to ${float(STARTING_CASH):,.0f} from join date)",
        "points": sliced,
    }
