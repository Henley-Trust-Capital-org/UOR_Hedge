"""Simulated order execution against Henley Trust Capital's internal SQLAlchemy ledger.

Execution architecture note:
Orders settle directly in our local/Postgres simulated ledger (models.User, models.Portfolio,
models.Transaction) rather than routing to Alpaca's Paper Trading API. Both GET /market/quote/{symbol}
and POST /trade/buy|sell share market_data.get_priced_equity_quote(symbol) server-side, guaranteeing
1:1 display-vs-execution parity without trusting any price from the client browser.
"""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

import models
import schemas
from database import get_db
from dependencies import get_current_user
from market_data import get_priced_equity_quote
from money import round_money, round_shares

router = APIRouter(prefix="/trade", tags=["Trading"])


@router.post("/buy", response_model=schemas.TradeResponse)
def buy_stock(
    trade_data: schemas.TradeRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    """Executes a virtual market buy order at the live ask price."""
    symbol = trade_data.symbol.upper()
    qty = trade_data.quantity  # already an exact Decimal

    # 1. Compute fill price server-side through the shared IEX pricing engine (never trust client input)
    priced = get_priced_equity_quote(symbol)
    if not priced.is_fillable or priced.ask is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=priced.unfillable_reason or f"No fillable ask price for '{symbol}' right now.",
        )
    price_per_share = priced.ask
    total_cost = round_money(price_per_share * qty)

    # 2. Check if user has sufficient cash
    if current_user.cash_balance < total_cost:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient funds. Required: ${total_cost:,.2f}, Available: ${current_user.cash_balance:,.2f}"
        )

    # 3. Deduct cash balance
    current_user.cash_balance -= total_cost

    # 4. Update or Create Portfolio entry
    portfolio_item = db.query(models.Portfolio).filter(
        models.Portfolio.user_id == current_user.id,
        models.Portfolio.symbol == symbol
    ).first()

    if portfolio_item:
        # Calculate new weighted average buy price
        total_existing_cost = portfolio_item.quantity * portfolio_item.average_buy_price
        new_total_qty = portfolio_item.quantity + qty
        portfolio_item.average_buy_price = round_shares((total_existing_cost + total_cost) / new_total_qty)
        portfolio_item.quantity = new_total_qty
    else:
        portfolio_item = models.Portfolio(
            user_id=current_user.id,
            symbol=symbol,
            quantity=qty,
            average_buy_price=price_per_share
        )
        db.add(portfolio_item)

    # 5. Log Transaction
    transaction_record = models.Transaction(
        user_id=current_user.id,
        symbol=symbol,
        order_type="BUY",
        quantity=qty,
        price_per_share=price_per_share,
        total_amount=total_cost
    )
    db.add(transaction_record)

    db.commit()

    return {
        "message": f"Successfully purchased {qty} shares of {symbol}",
        "symbol": symbol,
        "quantity": qty,
        "price_per_share": price_per_share,
        "total_cost": total_cost,
        "remaining_cash": current_user.cash_balance
    }


@router.post("/sell", response_model=schemas.TradeResponse)
def sell_stock(
    trade_data: schemas.TradeRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    """Executes a virtual market sell order at the live bid price."""
    symbol = trade_data.symbol.upper()
    qty = trade_data.quantity  # already an exact Decimal

    # 1. Check the user owns enough shares (before asking Alpaca for a price)
    portfolio_item = db.query(models.Portfolio).filter(
        models.Portfolio.user_id == current_user.id,
        models.Portfolio.symbol == symbol
    ).first()

    if not portfolio_item or portfolio_item.quantity < qty:
        owned = portfolio_item.quantity if portfolio_item else Decimal(0)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient shares to sell. You have {owned.normalize():f} shares of {symbol}."  # "2", not "2.000000"
        )

    # 2. Compute fill price server-side through the shared IEX pricing engine (never trust client input)
    priced = get_priced_equity_quote(symbol)
    if not priced.is_fillable or priced.bid is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=priced.unfillable_reason or f"No fillable bid price for '{symbol}' right now.",
        )
    price_per_share = priced.bid
    total_proceeds = round_money(price_per_share * qty)

    # 3. Deduct shares from portfolio (exact, so selling everything really reaches 0)
    portfolio_item.quantity -= qty
    if portfolio_item.quantity == 0:
        db.delete(portfolio_item)

    # 4. Add cash balance
    current_user.cash_balance += total_proceeds

    # 5. Log Transaction
    transaction_record = models.Transaction(
        user_id=current_user.id,
        symbol=symbol,
        order_type="SELL",
        quantity=qty,
        price_per_share=price_per_share,
        total_amount=total_proceeds
    )
    db.add(transaction_record)

    db.commit()

    return {
        "message": f"Successfully sold {qty} shares of {symbol}",
        "symbol": symbol,
        "quantity": qty,
        "price_per_share": price_per_share,
        "total_cost": total_proceeds,
        "remaining_cash": current_user.cash_balance
    }