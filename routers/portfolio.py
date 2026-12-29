from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

import models
import schemas
from database import get_db
from dependencies import get_current_user, get_current_user_id
from market_data import (
    get_company_names,
    get_latest_prices,
    get_previous_session_closes,
)
from portfolio_history import calculate_daily_pl, get_user_portfolio_history
from valuation import calculate_holdings_value, pending_dividend_totals

router = APIRouter(prefix="/portfolio", tags=["Portfolio"])


@router.get("", response_model=schemas.PortfolioResponse)
def get_portfolio(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Values the member's holdings at live market prices and returns their total equity and Daily P/L."""
    # 1. Pull the user's holdings and recent trade/dividend rows, then finish DB reads before Alpaca calls
    holdings = (
        db.query(models.Portfolio)
        .filter(models.Portfolio.user_id == current_user.id)
        .order_by(models.Portfolio.symbol)
        .all()
    )
    recent_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=10)
    recent_txs = (
        db.query(models.Transaction)
        .filter(
            models.Transaction.user_id == current_user.id,
            models.Transaction.timestamp >= recent_cutoff,
        )
        .all()
    )
    dividend_rows = (
        db.query(models.PendingDividend)
        .filter(models.PendingDividend.user_id == current_user.id)
        .all()
    )
    cash = float(current_user.cash_balance)
    pending = pending_dividend_totals(db, current_user.id).get(current_user.id, 0.0)

    # 2. Fetch live prices for every held symbol in ONE Alpaca request
    held_symbols = [holding.symbol for holding in holdings]
    prices = get_latest_prices(held_symbols)
    names = get_company_names(held_symbols)

    # 3. Value each holding
    holding_rows = []
    for holding in holdings:
        quantity, average_buy_price = float(holding.quantity), float(holding.average_buy_price)
        current_price = prices[holding.symbol]
        market_value = quantity * current_price
        cost_basis = quantity * average_buy_price
        holding_rows.append({
            "symbol": holding.symbol,
            "name": names[holding.symbol],
            "quantity": quantity,
            "average_buy_price": round(average_buy_price, 2),
            "current_price": round(current_price, 2),
            "market_value": round(market_value, 2),
            "unrealized_profit_loss": round(market_value - cost_basis, 2),
        })

    # 4. Total equity = cash + current value of all holdings + dividends owed but not yet paid
    holdings_value = calculate_holdings_value(holdings, prices)
    total_equity = round(cash + holdings_value + pending, 2)

    # 5. Live Daily P/L (0 Alpaca calls when the member holds nothing and hasn't traded recently)
    pl_symbols = sorted(set(held_symbols) | {tx.symbol for tx in recent_txs if tx.order_type in ("BUY", "SELL")})
    session_info = get_previous_session_closes(pl_symbols) if pl_symbols else None
    daily_pl, daily_pl_pct = calculate_daily_pl(
        holdings=holdings,
        live_prices=prices,
        transactions=recent_txs,
        pending_dividend_rows=dividend_rows,
        session_info=session_info,
        total_equity=total_equity,
    )

    return {
        "cash_balance": round(cash, 2),
        "holdings_value": round(holdings_value, 2),
        "pending_dividends": round(pending, 2),
        "total_equity": total_equity,
        "daily_pl": daily_pl,
        "daily_pl_pct": daily_pl_pct,
        "holdings": holding_rows,
    }


@router.get("/history", response_model=schemas.PortfolioHistoryResponse)
def get_portfolio_history(
    range: Annotated[
        schemas.PortfolioHistoryRange,
        Query(description="Timeframe: 1W, 1M, 3M, YTD, or ALL"),
    ] = "1M",
    user_id: str = Depends(get_current_user_id),
):
    """Daily portfolio equity curve + SPY benchmark scaled to starting cash from the member's join date."""
    return get_user_portfolio_history(user_id=user_id, range_key=range, include_live=True)
