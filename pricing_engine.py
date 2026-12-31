"""Pure, deterministic Decimal pricing and execution rules for US equities and options.

This module contains zero database sessions and zero network calls.
Live equity pricing accepts only real-time IEX data and never falls back to delayed SIP data.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from datetime import time as dt_time
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
MARKET_OPEN_ET = dt_time(9, 30)
MARKET_CLOSE_ET = dt_time(16, 0)

STANDARD_TICK = Decimal("0.01")
SUB_DOLLAR_TICK = Decimal("0.0001")
ONE_DOLLAR = Decimal("1.00")
BPS_DIVISOR = Decimal("10000")

DEFAULT_TIGHT_SPREAD_PCT = Decimal("0.0020")  # 20 bps / 0.20%
DEFAULT_MAX_QUOTE_TRADE_DIVERGENCE_PCT = Decimal("0.0050")  # 50 bps / 0.50%
DEFAULT_MAX_QUOTE_AGE_SECONDS = 300
DEFAULT_MAX_TRADE_AGE_SECONDS = 900

DEFAULT_TIER_HALF_SPREAD_BPS: dict[int, Decimal] = {
    1: Decimal("2"),
    2: Decimal("7.5"),
    3: Decimal("20"),
}

TIER_HALF_SPREAD_BOUNDS_BPS: dict[int, tuple[Decimal, Decimal]] = {
    1: (Decimal("1"), Decimal("3")),
    2: (Decimal("5"), Decimal("10")),
    3: (Decimal("15"), Decimal("30")),
}

TIER_1_DOLLAR_VOLUME = Decimal("500000000")  # $500M+ daily dollar volume
TIER_2_DOLLAR_VOLUME = Decimal("50000000")   # $50M-$500M daily dollar volume

TIER_1_SYMBOLS: frozenset[str] = frozenset({
    # Major US broad-market, sector, treasury, and commodity ETFs
    "SPY", "QQQ", "IWM", "DIA", "VOO", "VTI", "IVV", "QQQM", "RSP",
    "TLT", "GLD", "SLV", "XLF", "XLK", "XLE", "XLV", "XLI", "XLY",
    "XLP", "XLU", "SMH", "SOXX", "HYG", "LQD", "EEM", "EFA", "ARKK",
    # Top US mega-caps
    "NVDA", "AAPL", "MSFT", "AMZN", "GOOG", "GOOGL", "META", "TSLA",
    "BRK.B", "JPM", "AVGO", "LLY", "V", "MA", "XOM", "UNH", "WMT",
    "COST", "BAC", "HD", "PG", "NFLX", "ORCL", "CRM", "AMD", "INTC",
    "CSCO", "PEP", "KO", "MRK", "ABBV", "CVX", "WFC", "GS", "MS",
})

DEFAULT_OPTION_SLIPPAGE_BUFFER_PCT = Decimal("0.15")
MIN_OPTION_SLIPPAGE_BUFFER_PCT = Decimal("0.10")
MAX_OPTION_SLIPPAGE_BUFFER_PCT = Decimal("0.20")
DEFAULT_OPTION_MIN_OPEN_INTEREST = 50
DEFAULT_OPTION_MIN_VOLUME = 10
DEFAULT_MAX_NEAR_MONEY_SPREAD_PCT = Decimal("0.50")
NEAR_MONEY_SPOT_BAND_PCT = Decimal("0.10")
NEAR_MONEY_MIN_ABS_DELTA = Decimal("0.25")
NEAR_MONEY_MAX_ABS_DELTA = Decimal("0.75")

NumericInput = Decimal | int | float | str
LiquidityTier = Literal[1, 2, 3]
EquityPricingMode = Literal["live_iex", "synthetic_clamped", "unfillable"]


@dataclass(frozen=True)
class PricedEquityQuote:
    symbol: str
    bid: Decimal | None
    ask: Decimal | None
    last_price: Decimal | None
    spread: Decimal | None
    spread_bps: Decimal | None
    pricing_mode: EquityPricingMode
    liquidity_tier: LiquidityTier
    raw_iex_bid: Decimal | None
    raw_iex_ask: Decimal | None
    is_fillable: bool
    unfillable_reason: str | None
    feed: Literal["iex"] = "iex"


@dataclass(frozen=True)
class OptionPricingDecision:
    raw_bid: Decimal | None
    raw_ask: Decimal | None
    mid: Decimal | None
    spread: Decimal | None
    spread_pct: Decimal | None
    side: Literal["BUY", "SELL"]
    order_type: Literal["MARKET", "LIMIT"]
    is_fillable: bool
    unfillable_reason: str | None
    meets_liquidity: bool
    executable_threshold: Decimal | None
    should_fill: bool
    fill_price: Decimal | None
    rejection_reason: str | None = None


def _to_opt_decimal(value: NumericInput | None) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid monetary value.")
    if isinstance(value, Decimal):
        dec = value
    else:
        try:
            dec = Decimal(str(value))
        except (InvalidOperation, ValueError) as err:
            raise ValueError(f"Invalid numeric input: {value!r}") from err
    if not dec.is_finite():
        raise ValueError(f"Non-finite numeric input: {value!r}")
    return dec


def _ensure_utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc) if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def tick_size_for_price(price: Decimal) -> Decimal:
    """Valid Reg NMS US equity tick size: $0.01 at or above $1.00, $0.0001 below $1.00."""
    return STANDARD_TICK if price >= ONE_DOLLAR else SUB_DOLLAR_TICK


def _quantize_price(price: Decimal) -> Decimal:
    tick = tick_size_for_price(price)
    return price.quantize(tick, rounding=ROUND_HALF_UP)


def is_regular_market_session(now_utc: datetime) -> bool:
    """True during regular US equity market hours: Monday-Friday, 09:30-16:00 America/New_York."""
    now_et = _ensure_utc(now_utc).astimezone(NEW_YORK)
    return now_et.weekday() < 5 and MARKET_OPEN_ET <= now_et.time() < MARKET_CLOSE_ET


def _resolve_tier_half_spreads(
    overrides: Mapping[int, NumericInput] | None,
) -> dict[int, Decimal]:
    resolved = dict(DEFAULT_TIER_HALF_SPREAD_BPS)
    if not overrides:
        return resolved
    for tier, raw_val in overrides.items():
        if tier not in TIER_HALF_SPREAD_BOUNDS_BPS:
            raise ValueError(f"Unsupported liquidity tier: {tier!r}. Expected 1, 2, or 3.")
        bps = _to_opt_decimal(raw_val)
        low, high = TIER_HALF_SPREAD_BOUNDS_BPS[tier]
        if bps is None or not (low <= bps <= high):
            raise ValueError(
                f"Tier {tier} half-spread {bps} bps must be between {low} and {high} bps."
            )
        resolved[tier] = bps
    return resolved


def classify_liquidity_tier(
    symbol: str,
    avg_daily_dollar_volume: NumericInput | None = None,
    current_day_dollar_volume: NumericInput | None = None,
) -> LiquidityTier:
    """Classify a US equity into Liquidity Tier 1, 2, or 3 with zero outbound API calls."""
    cleaned_symbol = symbol.strip().upper()
    if cleaned_symbol in TIER_1_SYMBOLS:
        return 1

    adv = _to_opt_decimal(avg_daily_dollar_volume)
    curr_dv = _to_opt_decimal(current_day_dollar_volume)
    dollar_volume = adv if (adv is not None and adv > 0) else curr_dv

    if dollar_volume is None or dollar_volume <= 0:
        return 3
    if dollar_volume >= TIER_1_DOLLAR_VOLUME:
        return 1
    if dollar_volume >= TIER_2_DOLLAR_VOLUME:
        return 2
    return 3


def compute_equity_quote(
    symbol: str,
    raw_bid: NumericInput | None,
    raw_ask: NumericInput | None,
    latest_trade: NumericInput | None,
    quote_ts: datetime | None = None,
    trade_ts: datetime | None = None,
    liquidity_tier: LiquidityTier = 3,
    now_utc: datetime | None = None,
    *,
    feed: str = "iex",
    tight_spread_pct: NumericInput = DEFAULT_TIGHT_SPREAD_PCT,
    max_quote_trade_divergence_pct: NumericInput = DEFAULT_MAX_QUOTE_TRADE_DIVERGENCE_PCT,
    max_quote_age_seconds: int = DEFAULT_MAX_QUOTE_AGE_SECONDS,
    max_trade_age_seconds: int = DEFAULT_MAX_TRADE_AGE_SECONDS,
    tier_half_spreads_bps: Mapping[int, NumericInput] | None = None,
) -> PricedEquityQuote:
    """Compute a deterministic, anti-exploit IEX equity quote for both UI display and simulated fills."""
    normalized_feed = str(feed).strip().lower()
    if normalized_feed != "iex":
        raise ValueError(
            f"Live equity pricing strictly requires the real-time 'iex' feed; '{feed}' is forbidden."
        )
    if liquidity_tier not in (1, 2, 3):
        raise ValueError(f"Invalid liquidity_tier {liquidity_tier!r}. Expected 1, 2, or 3.")

    cleaned_symbol = symbol.strip().upper()
    resolved_tier_bps = _resolve_tier_half_spreads(tier_half_spreads_bps)
    tight_limit = _to_opt_decimal(tight_spread_pct)
    divergence_limit = _to_opt_decimal(max_quote_trade_divergence_pct)
    assert tight_limit is not None and divergence_limit is not None

    bid_dec = _to_opt_decimal(raw_bid)
    ask_dec = _to_opt_decimal(raw_ask)
    trade_dec = _to_opt_decimal(latest_trade)

    raw_iex_bid = _quantize_price(bid_dec) if (bid_dec is not None and bid_dec > 0) else None
    raw_iex_ask = _quantize_price(ask_dec) if (ask_dec is not None and ask_dec > 0) else None
    has_positive_trade = trade_dec is not None and trade_dec > 0
    display_last_price = _quantize_price(trade_dec) if has_positive_trade else None

    effective_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    now_et = effective_now.astimezone(NEW_YORK)

    # Reject market execution outside regular US trading hours so stale closing prints cannot be front-run
    if not is_regular_market_session(effective_now):
        return PricedEquityQuote(
            symbol=cleaned_symbol,
            bid=None,
            ask=None,
            last_price=display_last_price,
            spread=None,
            spread_bps=None,
            pricing_mode="unfillable",
            liquidity_tier=liquidity_tier,
            raw_iex_bid=raw_iex_bid,
            raw_iex_ask=raw_iex_ask,
            is_fillable=False,
            unfillable_reason="Market is closed outside regular US trading hours (09:30-16:00 ET, Mon-Fri).",
            feed="iex",
        )

    trade_is_stale = False
    if has_positive_trade and trade_ts is not None:
        trade_utc = _ensure_utc(trade_ts)
        trade_age = (effective_now - trade_utc).total_seconds()
        if trade_utc.astimezone(NEW_YORK).date() != now_et.date() or trade_age > max_trade_age_seconds:
            trade_is_stale = True

    has_fresh_trade = has_positive_trade and not trade_is_stale

    # 1. Pass-through live IEX quote when tight, valid, fresh, and not detached from a fresh trade
    if (
        bid_dec is not None
        and ask_dec is not None
        and bid_dec > 0
        and ask_dec > 0
        and ask_dec >= bid_dec
    ):
        raw_mid = (bid_dec + ask_dec) / Decimal("2")
        raw_spread_pct = (ask_dec - bid_dec) / raw_mid

        quote_is_fresh = True
        if quote_ts is not None:
            quote_utc = _ensure_utc(quote_ts)
            quote_age = (effective_now - quote_utc).total_seconds()
            if quote_utc.astimezone(NEW_YORK).date() != now_et.date() or quote_age > max_quote_age_seconds:
                quote_is_fresh = False

        quote_is_detached = False
        if has_fresh_trade and trade_dec is not None:
            if trade_dec < bid_dec and (bid_dec - trade_dec) / trade_dec > divergence_limit:
                quote_is_detached = True
            elif trade_dec > ask_dec and (trade_dec - ask_dec) / trade_dec > divergence_limit:
                quote_is_detached = True

        if raw_spread_pct <= tight_limit and quote_is_fresh and not quote_is_detached:
            tick = tick_size_for_price(raw_mid)
            final_bid = bid_dec.quantize(tick, rounding=ROUND_FLOOR)
            final_ask = ask_dec.quantize(tick, rounding=ROUND_CEILING)
            spread = final_ask - final_bid
            mid_out = (final_bid + final_ask) / Decimal("2")
            spread_bps = ((spread / mid_out) * BPS_DIVISOR).quantize(STANDARD_TICK, rounding=ROUND_HALF_UP)
            last_px = display_last_price if display_last_price is not None else _quantize_price(raw_mid)
            return PricedEquityQuote(
                symbol=cleaned_symbol,
                bid=final_bid,
                ask=final_ask,
                last_price=last_px,
                spread=spread,
                spread_bps=spread_bps,
                pricing_mode="live_iex",
                liquidity_tier=liquidity_tier,
                raw_iex_bid=raw_iex_bid,
                raw_iex_ask=raw_iex_ask,
                is_fillable=True,
                unfillable_reason=None,
                feed="iex",
            )

    # 2. Synthetic spread fallback anchored strictly to a fresh latest_trade (never average broken bid/ask)
    if not has_positive_trade or trade_dec is None:
        return PricedEquityQuote(
            symbol=cleaned_symbol,
            bid=None,
            ask=None,
            last_price=None,
            spread=None,
            spread_bps=None,
            pricing_mode="unfillable",
            liquidity_tier=liquidity_tier,
            raw_iex_bid=raw_iex_bid,
            raw_iex_ask=raw_iex_ask,
            is_fillable=False,
            unfillable_reason="No recent IEX trade available to anchor quote.",
            feed="iex",
        )

    if trade_is_stale:
        return PricedEquityQuote(
            symbol=cleaned_symbol,
            bid=None,
            ask=None,
            last_price=display_last_price,
            spread=None,
            spread_bps=None,
            pricing_mode="unfillable",
            liquidity_tier=liquidity_tier,
            raw_iex_bid=raw_iex_bid,
            raw_iex_ask=raw_iex_ask,
            is_fillable=False,
            unfillable_reason="Latest IEX trade is stale during active market hours.",
            feed="iex",
        )

    anchor = trade_dec
    half_spread_rate = resolved_tier_bps[liquidity_tier] / BPS_DIVISOR
    tick = tick_size_for_price(anchor)

    final_bid = (anchor * (Decimal("1") - half_spread_rate)).quantize(tick, rounding=ROUND_FLOOR)
    final_ask = (anchor * (Decimal("1") + half_spread_rate)).quantize(tick, rounding=ROUND_CEILING)

    if final_bid <= 0:
        final_bid = tick
    if final_ask <= final_bid:
        final_ask = final_bid + tick

    spread = final_ask - final_bid
    mid_out = (final_bid + final_ask) / Decimal("2")
    spread_bps = ((spread / mid_out) * BPS_DIVISOR).quantize(STANDARD_TICK, rounding=ROUND_HALF_UP)

    return PricedEquityQuote(
        symbol=cleaned_symbol,
        bid=final_bid,
        ask=final_ask,
        last_price=display_last_price,
        spread=spread,
        spread_bps=spread_bps,
        pricing_mode="synthetic_clamped",
        liquidity_tier=liquidity_tier,
        raw_iex_bid=raw_iex_bid,
        raw_iex_ask=raw_iex_ask,
        is_fillable=True,
        unfillable_reason=None,
        feed="iex",
    )


def evaluate_option_quote_and_fill(
    raw_bid: NumericInput | None,
    raw_ask: NumericInput | None,
    side: str,
    order_type: str,
    limit_price: NumericInput | None = None,
    open_interest: int | None = None,
    volume: int | None = None,
    is_near_the_money: bool = False,
    *,
    underlying_price: NumericInput | None = None,
    strike_price: NumericInput | None = None,
    delta: NumericInput | None = None,
    slippage_buffer_pct: NumericInput = DEFAULT_OPTION_SLIPPAGE_BUFFER_PCT,
    min_oi: int = DEFAULT_OPTION_MIN_OPEN_INTEREST,
    min_volume: int = DEFAULT_OPTION_MIN_VOLUME,
    max_near_money_spread_pct: NumericInput = DEFAULT_MAX_NEAR_MONEY_SPREAD_PCT,
) -> OptionPricingDecision:
    """Validate an option quote without spread compression and decide realistic market/limit fill price."""
    side_norm = side.strip().upper()
    if side_norm not in ("BUY", "SELL"):
        raise ValueError(f"Invalid option side {side!r}. Expected 'BUY' or 'SELL'.")

    order_type_norm = order_type.strip().upper()
    if order_type_norm not in ("MARKET", "LIMIT"):
        raise ValueError(f"Invalid option order_type {order_type!r}. Expected 'MARKET' or 'LIMIT'.")

    buffer_dec = _to_opt_decimal(slippage_buffer_pct)
    if buffer_dec is None or not (MIN_OPTION_SLIPPAGE_BUFFER_PCT <= buffer_dec <= MAX_OPTION_SLIPPAGE_BUFFER_PCT):
        raise ValueError(
            f"slippage_buffer_pct {buffer_dec} must be between "
            f"{MIN_OPTION_SLIPPAGE_BUFFER_PCT} and {MAX_OPTION_SLIPPAGE_BUFFER_PCT}."
        )

    limit_dec = _to_opt_decimal(limit_price)
    if order_type_norm == "LIMIT" and (limit_dec is None or limit_dec <= 0):
        raise ValueError("A positive limit_price is required for LIMIT option orders.")

    bid_dec = _to_opt_decimal(raw_bid)
    ask_dec = _to_opt_decimal(raw_ask)
    meets_liquidity = ((open_interest or 0) >= min_oi) or ((volume or 0) >= min_volume)

    # 1. Broken-quote guard (never compress or fabricate option quotes)
    if bid_dec is None or ask_dec is None or bid_dec <= 0 or ask_dec <= 0:
        reason = "Missing or zero option bid/ask quote."
        return OptionPricingDecision(
            raw_bid=bid_dec,
            raw_ask=ask_dec,
            mid=None,
            spread=None,
            spread_pct=None,
            side=side_norm,  # type: ignore[arg-type]
            order_type=order_type_norm,  # type: ignore[arg-type]
            is_fillable=False,
            unfillable_reason=reason,
            meets_liquidity=meets_liquidity,
            executable_threshold=None,
            should_fill=False,
            fill_price=None,
            rejection_reason=reason,
        )

    if ask_dec < bid_dec:
        reason = "Crossed option quote (ask < bid)."
        return OptionPricingDecision(
            raw_bid=bid_dec,
            raw_ask=ask_dec,
            mid=None,
            spread=None,
            spread_pct=None,
            side=side_norm,  # type: ignore[arg-type]
            order_type=order_type_norm,  # type: ignore[arg-type]
            is_fillable=False,
            unfillable_reason=reason,
            meets_liquidity=meets_liquidity,
            executable_threshold=None,
            should_fill=False,
            fill_price=None,
            rejection_reason=reason,
        )

    spread = ask_dec - bid_dec
    mid = (bid_dec + ask_dec) / Decimal("2")
    spread_pct = spread / mid

    near_money = bool(is_near_the_money)
    if not near_money and delta is not None:
        abs_delta = abs(_to_opt_decimal(delta) or Decimal("0"))
        near_money = NEAR_MONEY_MIN_ABS_DELTA <= abs_delta <= NEAR_MONEY_MAX_ABS_DELTA
    if not near_money and underlying_price is not None and strike_price is not None:
        spot = _to_opt_decimal(underlying_price)
        strike = _to_opt_decimal(strike_price)
        if spot is not None and strike is not None and spot > 0:
            near_money = abs(strike - spot) / spot <= NEAR_MONEY_SPOT_BAND_PCT

    max_ntm_spread = _to_opt_decimal(max_near_money_spread_pct)
    assert max_ntm_spread is not None
    if near_money and spread_pct > max_ntm_spread:
        reason = "Wide/stale quote on active strike (>50% spread)"
        return OptionPricingDecision(
            raw_bid=bid_dec,
            raw_ask=ask_dec,
            mid=mid,
            spread=spread,
            spread_pct=spread_pct,
            side=side_norm,  # type: ignore[arg-type]
            order_type=order_type_norm,  # type: ignore[arg-type]
            is_fillable=False,
            unfillable_reason=reason,
            meets_liquidity=meets_liquidity,
            executable_threshold=None,
            should_fill=False,
            fill_price=None,
            rejection_reason=reason,
        )

    # 2. Market orders always fill at full displayed raw_ask (BUY) or raw_bid (SELL)
    if order_type_norm == "MARKET":
        fill_px = ask_dec if side_norm == "BUY" else bid_dec
        return OptionPricingDecision(
            raw_bid=bid_dec,
            raw_ask=ask_dec,
            mid=mid,
            spread=spread,
            spread_pct=spread_pct,
            side=side_norm,  # type: ignore[arg-type]
            order_type="MARKET",
            is_fillable=True,
            unfillable_reason=None,
            meets_liquidity=meets_liquidity,
            executable_threshold=fill_px,
            should_fill=True,
            fill_price=fill_px,
            rejection_reason=None,
        )

    # 3. Limit orders: midpoint + slippage buffer only when OI/volume thresholds hold
    assert limit_dec is not None
    if side_norm == "BUY":
        if meets_liquidity:
            threshold = min(ask_dec, mid + buffer_dec * spread)
            if limit_dec >= threshold:
                tick_exec = min(ask_dec, threshold.quantize(STANDARD_TICK, rounding=ROUND_CEILING))
                fill_px = min(limit_dec, tick_exec)
                return OptionPricingDecision(
                    raw_bid=bid_dec,
                    raw_ask=ask_dec,
                    mid=mid,
                    spread=spread,
                    spread_pct=spread_pct,
                    side="BUY",
                    order_type="LIMIT",
                    is_fillable=True,
                    unfillable_reason=None,
                    meets_liquidity=True,
                    executable_threshold=threshold,
                    should_fill=True,
                    fill_price=fill_px,
                    rejection_reason=None,
                )
            return OptionPricingDecision(
                raw_bid=bid_dec,
                raw_ask=ask_dec,
                mid=mid,
                spread=spread,
                spread_pct=spread_pct,
                side="BUY",
                order_type="LIMIT",
                is_fillable=True,
                unfillable_reason=None,
                meets_liquidity=True,
                executable_threshold=threshold,
                should_fill=False,
                fill_price=None,
                rejection_reason="Buy limit is below midpoint plus slippage threshold.",
            )

        # Illiquid strike: must cross full displayed ask
        if limit_dec >= ask_dec:
            return OptionPricingDecision(
                raw_bid=bid_dec,
                raw_ask=ask_dec,
                mid=mid,
                spread=spread,
                spread_pct=spread_pct,
                side="BUY",
                order_type="LIMIT",
                is_fillable=True,
                unfillable_reason=None,
                meets_liquidity=False,
                executable_threshold=ask_dec,
                should_fill=True,
                fill_price=ask_dec,
                rejection_reason=None,
            )
        return OptionPricingDecision(
            raw_bid=bid_dec,
            raw_ask=ask_dec,
            mid=mid,
            spread=spread,
            spread_pct=spread_pct,
            side="BUY",
            order_type="LIMIT",
            is_fillable=True,
            unfillable_reason=None,
            meets_liquidity=False,
            executable_threshold=ask_dec,
            should_fill=False,
            fill_price=None,
            rejection_reason="Illiquid option strike requires limit_price >= raw_ask to fill.",
        )

    # SELL limit order
    if meets_liquidity:
        threshold = max(bid_dec, mid - buffer_dec * spread)
        if limit_dec <= threshold:
            tick_exec = max(bid_dec, threshold.quantize(STANDARD_TICK, rounding=ROUND_FLOOR))
            fill_px = max(limit_dec, tick_exec)
            return OptionPricingDecision(
                raw_bid=bid_dec,
                raw_ask=ask_dec,
                mid=mid,
                spread=spread,
                spread_pct=spread_pct,
                side="SELL",
                order_type="LIMIT",
                is_fillable=True,
                unfillable_reason=None,
                meets_liquidity=True,
                executable_threshold=threshold,
                should_fill=True,
                fill_price=fill_px,
                rejection_reason=None,
            )
        return OptionPricingDecision(
            raw_bid=bid_dec,
            raw_ask=ask_dec,
            mid=mid,
            spread=spread,
            spread_pct=spread_pct,
            side="SELL",
            order_type="LIMIT",
            is_fillable=True,
            unfillable_reason=None,
            meets_liquidity=True,
            executable_threshold=threshold,
            should_fill=False,
            fill_price=None,
            rejection_reason="Sell limit is above midpoint minus slippage threshold.",
        )

    # Illiquid strike: must cross full displayed bid
    if limit_dec <= bid_dec:
        return OptionPricingDecision(
            raw_bid=bid_dec,
            raw_ask=ask_dec,
            mid=mid,
            spread=spread,
            spread_pct=spread_pct,
            side="SELL",
            order_type="LIMIT",
            is_fillable=True,
            unfillable_reason=None,
            meets_liquidity=False,
            executable_threshold=bid_dec,
            should_fill=True,
            fill_price=bid_dec,
            rejection_reason=None,
        )
    return OptionPricingDecision(
        raw_bid=bid_dec,
        raw_ask=ask_dec,
        mid=mid,
        spread=spread,
        spread_pct=spread_pct,
        side="SELL",
        order_type="LIMIT",
        is_fillable=True,
        unfillable_reason=None,
        meets_liquidity=False,
        executable_threshold=bid_dec,
        should_fill=False,
        fill_price=None,
        rejection_reason="Illiquid option strike requires limit_price <= raw_bid to fill.",
    )
