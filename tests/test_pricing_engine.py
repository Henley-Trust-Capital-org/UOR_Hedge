"""Pure unit tests for pricing_engine.py (equity spread clamping, tier classification, and options guards)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from pricing_engine import (
    classify_liquidity_tier,
    compute_equity_quote,
    evaluate_option_quote_and_fill,
    is_regular_market_session,
)

# Wednesday 10:30 ET (regular US trading session)
ACTIVE_NOW = datetime(2026, 12, 30, 15, 30, tzinfo=timezone.utc)


# ---------- Anti-Exploit Feed & Market Session Rules ----------


def test_compute_equity_quote_rejects_delayed_sip_feed():
    with pytest.raises(ValueError, match="iex"):
        compute_equity_quote(
            symbol="NVDA",
            raw_bid="140.00",
            raw_ask="140.05",
            latest_trade="140.02",
            quote_ts=ACTIVE_NOW,
            trade_ts=ACTIVE_NOW,
            liquidity_tier=1,
            now_utc=ACTIVE_NOW,
            feed="sip",
        )


def test_is_regular_market_session_boundaries():
    # Pre-market 09:29 ET -> False
    assert is_regular_market_session(datetime(2026, 12, 30, 14, 29, tzinfo=timezone.utc)) is False
    # Market open 09:30 ET -> True
    assert is_regular_market_session(datetime(2026, 12, 30, 14, 30, tzinfo=timezone.utc)) is True
    # Closing bell 16:00 ET -> False
    assert is_regular_market_session(datetime(2026, 12, 30, 21, 0, tzinfo=timezone.utc)) is False
    # Saturday 11:00 ET -> False
    assert is_regular_market_session(datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)) is False


# ---------- Equity Pass-Through vs Synthetic Clamping ----------


def test_tight_iex_quote_passes_through_directly():
    # 20 bps exact boundary: (100.10 - 99.90) / 100.00 == 0.0020
    q = compute_equity_quote(
        symbol="SPY",
        raw_bid=Decimal("99.90"),
        raw_ask=Decimal("100.10"),
        latest_trade=Decimal("100.00"),
        quote_ts=ACTIVE_NOW,
        trade_ts=ACTIVE_NOW,
        liquidity_tier=1,
        now_utc=ACTIVE_NOW,
    )
    assert q.pricing_mode == "live_iex"
    assert q.is_fillable is True
    assert q.bid == Decimal("99.90")
    assert q.ask == Decimal("100.10")
    assert q.spread == Decimal("0.20")
    assert q.spread_bps == Decimal("20.00")
    assert q.feed == "iex"


def test_wide_iex_quote_never_averages_broken_bid_ask_and_anchors_to_latest_trade():
    # Raw IEX bid/ask (139.20 / 141.10) has midpoint 140.15, while latest_trade is 140.03.
    # Must anchor strictly to 140.03 (+/- 2 bps Tier 1) -> floor 140.001994 = 140.00, ceil 140.058006 = 140.06.
    q = compute_equity_quote(
        symbol="NVDA",
        raw_bid=Decimal("139.20"),
        raw_ask=Decimal("141.10"),
        latest_trade=Decimal("140.03"),
        quote_ts=ACTIVE_NOW,
        trade_ts=ACTIVE_NOW,
        liquidity_tier=1,
        now_utc=ACTIVE_NOW,
    )
    assert q.pricing_mode == "synthetic_clamped"
    assert q.is_fillable is True
    assert q.bid == Decimal("140.00")
    assert q.ask == Decimal("140.06")
    assert q.last_price == Decimal("140.03")
    assert q.spread == Decimal("0.06")
    assert q.spread_bps == Decimal("4.28")
    assert q.raw_iex_bid == Decimal("139.20")
    assert q.raw_iex_ask == Decimal("141.10")


def test_missing_or_crossed_quote_falls_back_to_synthetic_clamping():
    # Missing ask (0) on Tier 2 (+/- 7.5 bps): 100.00 * (1 - 0.00075) = 99.925 -> 99.92; ask = 100.075 -> 100.08
    missing_side = compute_equity_quote(
        symbol="MIDCAP",
        raw_bid=Decimal("99.50"),
        raw_ask=Decimal("0"),
        latest_trade=Decimal("100.00"),
        quote_ts=ACTIVE_NOW,
        trade_ts=ACTIVE_NOW,
        liquidity_tier=2,
        now_utc=ACTIVE_NOW,
    )
    assert missing_side.pricing_mode == "synthetic_clamped"
    assert missing_side.bid == Decimal("99.92")
    assert missing_side.ask == Decimal("100.08")
    assert missing_side.raw_iex_bid == Decimal("99.50")
    assert missing_side.raw_iex_ask is None

    # Crossed quote (ask < bid) on Tier 3 (+/- 20 bps): 50.00 * 0.998 = 49.90; 50.00 * 1.002 = 50.10
    crossed = compute_equity_quote(
        symbol="SMCAP",
        raw_bid=Decimal("50.40"),
        raw_ask=Decimal("50.10"),
        latest_trade=Decimal("50.00"),
        quote_ts=ACTIVE_NOW,
        trade_ts=ACTIVE_NOW,
        liquidity_tier=3,
        now_utc=ACTIVE_NOW,
    )
    assert crossed.pricing_mode == "synthetic_clamped"
    assert crossed.bid == Decimal("49.90")
    assert crossed.ask == Decimal("50.10")
    assert crossed.spread == Decimal("0.20")
    assert crossed.spread_bps == Decimal("40.00")


def test_detached_tight_quote_falls_back_to_latest_trade():
    # Quote appears tight (100.60 / 100.65 = 5 bps) but sits > 0.50% away from fresh trade at 100.00
    q = compute_equity_quote(
        symbol="AAPL",
        raw_bid=Decimal("100.60"),
        raw_ask=Decimal("100.65"),
        latest_trade=Decimal("100.00"),
        quote_ts=ACTIVE_NOW,
        trade_ts=ACTIVE_NOW,
        liquidity_tier=1,
        now_utc=ACTIVE_NOW,
    )
    assert q.pricing_mode == "synthetic_clamped"
    assert q.bid == Decimal("99.98")
    assert q.ask == Decimal("100.02")


def test_tick_size_rounding_guard_prevents_zero_spread_and_handles_sub_dollar():
    # $10.00 Tier 1 (+/- 2 bps -> 9.998 / 10.002 -> floor 9.99, ceil 10.01 -> 2 cents >= 1 tick)
    ten_dollar = compute_equity_quote(
        symbol="F",
        raw_bid=Decimal("0"),
        raw_ask=Decimal("0"),
        latest_trade=Decimal("10.00"),
        trade_ts=ACTIVE_NOW,
        liquidity_tier=1,
        now_utc=ACTIVE_NOW,
    )
    assert ten_dollar.bid == Decimal("9.99")
    assert ten_dollar.ask == Decimal("10.01")
    assert ten_dollar.ask - ten_dollar.bid >= Decimal("0.01")

    # Sub-dollar $0.50 Tier 3 (+/- 20 bps -> 0.4990 / 0.5010, $0.0001 tick precision)
    penny = compute_equity_quote(
        symbol="PENNY",
        raw_bid=Decimal("0.40"),
        raw_ask=Decimal("0.60"),
        latest_trade=Decimal("0.50"),
        trade_ts=ACTIVE_NOW,
        liquidity_tier=3,
        now_utc=ACTIVE_NOW,
    )
    assert penny.bid == Decimal("0.4990")
    assert penny.ask == Decimal("0.5010")
    assert penny.spread == Decimal("0.0020")

    # Ultra-low $0.0001 sub-dollar stock never produces bid <= 0 or zero spread
    micro = compute_equity_quote(
        symbol="MICRO",
        raw_bid=None,
        raw_ask=None,
        latest_trade=Decimal("0.0001"),
        trade_ts=ACTIVE_NOW,
        liquidity_tier=1,
        now_utc=ACTIVE_NOW,
    )
    assert micro.bid == Decimal("0.0001")
    assert micro.ask == Decimal("0.0002")


def test_configurable_tier_half_spread_bounds_validation():
    q = compute_equity_quote(
        symbol="SPY",
        raw_bid=Decimal("0"),
        raw_ask=Decimal("0"),
        latest_trade=Decimal("100.00"),
        trade_ts=ACTIVE_NOW,
        liquidity_tier=1,
        now_utc=ACTIVE_NOW,
        tier_half_spreads_bps={1: Decimal("3")},
    )
    assert q.bid == Decimal("99.97")
    assert q.ask == Decimal("100.03")

    with pytest.raises(ValueError, match="Tier 1"):
        compute_equity_quote(
            symbol="SPY",
            raw_bid=Decimal("0"),
            raw_ask=Decimal("0"),
            latest_trade=Decimal("100.00"),
            liquidity_tier=1,
            now_utc=ACTIVE_NOW,
            tier_half_spreads_bps={1: Decimal("0.5")},
        )


def test_stale_or_missing_trade_marks_quote_unfillable_during_active_hours():
    stale_ts = ACTIVE_NOW - timedelta(minutes=25)
    stale_q = compute_equity_quote(
        symbol="ILLIQ",
        raw_bid=Decimal("10.00"),
        raw_ask=Decimal("12.00"),
        latest_trade=Decimal("11.00"),
        quote_ts=stale_ts,
        trade_ts=stale_ts,
        liquidity_tier=3,
        now_utc=ACTIVE_NOW,
    )
    assert stale_q.is_fillable is False
    assert stale_q.pricing_mode == "unfillable"
    assert stale_q.bid is None
    assert stale_q.ask is None
    assert stale_q.last_price == Decimal("11.00")
    assert "stale" in (stale_q.unfillable_reason or "").lower()

    missing_q = compute_equity_quote(
        symbol="NOTRADE",
        raw_bid=Decimal("0"),
        raw_ask=Decimal("0"),
        latest_trade=None,
        liquidity_tier=3,
        now_utc=ACTIVE_NOW,
    )
    assert missing_q.is_fillable is False
    assert missing_q.last_price is None


# ---------- Liquidity Tier Classifier ----------


def test_classify_liquidity_tier_curated_and_dollar_volume_thresholds():
    assert classify_liquidity_tier("nvda") == 1
    assert classify_liquidity_tier("SPY", avg_daily_dollar_volume=0) == 1
    assert classify_liquidity_tier("BRK.B") == 1

    assert classify_liquidity_tier("CUSTOM1", avg_daily_dollar_volume=Decimal("500000000")) == 1
    assert classify_liquidity_tier("CUSTOM2", avg_daily_dollar_volume=Decimal("499999999")) == 2
    assert classify_liquidity_tier("CUSTOM2", avg_daily_dollar_volume=Decimal("50000000")) == 2
    assert classify_liquidity_tier("CUSTOM3", avg_daily_dollar_volume=Decimal("49999999")) == 3
    assert classify_liquidity_tier("UNKNOWN") == 3
    assert classify_liquidity_tier("INTRADAY", avg_daily_dollar_volume=None, current_day_dollar_volume=75_000_000) == 2


# ---------- Options Pricing & Execution Validation Guards ----------


def test_option_broken_and_crossed_quotes_are_rejected_without_compression():
    zero_bid = evaluate_option_quote_and_fill(
        raw_bid=Decimal("0.00"),
        raw_ask=Decimal("1.20"),
        side="BUY",
        order_type="MARKET",
    )
    assert zero_bid.is_fillable is False
    assert zero_bid.should_fill is False
    assert zero_bid.fill_price is None

    crossed = evaluate_option_quote_and_fill(
        raw_bid=Decimal("1.50"),
        raw_ask=Decimal("1.40"),
        side="SELL",
        order_type="MARKET",
    )
    assert crossed.is_fillable is False
    assert crossed.should_fill is False


def test_option_near_the_money_wide_spread_over_50_pct_is_rejected():
    # mid = 2.00, spread = 1.20 -> spread_pct = 60% > 50% on active NTM strike
    ntm_flag = evaluate_option_quote_and_fill(
        raw_bid=Decimal("1.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="MARKET",
        is_near_the_money=True,
    )
    assert ntm_flag.is_fillable is False
    assert ntm_flag.unfillable_reason == "Wide/stale quote on active strike (>50% spread)"

    # Also detected automatically via delta (|delta| = 0.50) or spot/strike (+/-10%)
    ntm_delta = evaluate_option_quote_and_fill(
        raw_bid=Decimal("1.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="MARKET",
        delta=Decimal("-0.45"),
    )
    assert ntm_delta.is_fillable is False

    ntm_spot = evaluate_option_quote_and_fill(
        raw_bid=Decimal("1.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="MARKET",
        underlying_price=Decimal("100.00"),
        strike_price=Decimal("105.00"),
    )
    assert ntm_spot.is_fillable is False

    # Far OTM strike (|delta| = 0.08, 30% OTM) with >50% spread is genuinely wide, NOT rejected as stale NTM
    far_otm = evaluate_option_quote_and_fill(
        raw_bid=Decimal("0.20"),
        raw_ask=Decimal("0.35"),
        side="BUY",
        order_type="MARKET",
        delta=Decimal("0.08"),
        underlying_price=Decimal("100.00"),
        strike_price=Decimal("130.00"),
    )
    assert far_otm.is_fillable is True
    assert far_otm.should_fill is True
    assert far_otm.fill_price == Decimal("0.35")
    assert far_otm.raw_bid == Decimal("0.20")
    assert far_otm.raw_ask == Decimal("0.35")


def test_option_market_orders_fill_at_full_raw_bid_or_ask():
    buy_mkt = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="MARKET",
        open_interest=500,
    )
    assert buy_mkt.should_fill is True
    assert buy_mkt.fill_price == Decimal("2.60")

    sell_mkt = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="SELL",
        order_type="MARKET",
        open_interest=500,
    )
    assert sell_mkt.should_fill is True
    assert sell_mkt.fill_price == Decimal("2.40")


def test_option_limit_orders_apply_slippage_buffer_when_liquid_and_full_spread_when_illiquid():
    # Quote: 2.40 x 2.60 -> mid = 2.50, spread = 0.20, 15% buffer = 0.03
    # Liquid buy threshold = 2.53; liquid sell threshold = 2.47
    buy_too_low = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="LIMIT",
        limit_price=Decimal("2.52"),
        open_interest=100,
    )
    assert buy_too_low.is_fillable is True
    assert buy_too_low.should_fill is False
    assert buy_too_low.fill_price is None

    buy_fills = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="LIMIT",
        limit_price=Decimal("2.55"),
        open_interest=100,
    )
    assert buy_fills.should_fill is True
    assert buy_fills.fill_price == Decimal("2.53")
    assert buy_fills.fill_price <= Decimal("2.55")

    sell_too_high = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="SELL",
        order_type="LIMIT",
        limit_price=Decimal("2.48"),
        volume=15,
    )
    assert sell_too_high.should_fill is False

    sell_fills = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="SELL",
        order_type="LIMIT",
        limit_price=Decimal("2.45"),
        volume=15,
    )
    assert sell_fills.should_fill is True
    assert sell_fills.fill_price == Decimal("2.47")
    assert sell_fills.fill_price >= Decimal("2.45")

    # Illiquid strike (OI < 50 and volume < 10): midpoint+slippage does NOT fill; must cross full ask/bid
    illiquid_mid_buy = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="LIMIT",
        limit_price=Decimal("2.58"),
        open_interest=12,
        volume=3,
    )
    assert illiquid_mid_buy.meets_liquidity is False
    assert illiquid_mid_buy.should_fill is False

    illiquid_cross_buy = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="BUY",
        order_type="LIMIT",
        limit_price=Decimal("2.65"),
        open_interest=12,
        volume=3,
    )
    assert illiquid_cross_buy.should_fill is True
    assert illiquid_cross_buy.fill_price == Decimal("2.60")

    illiquid_cross_sell = evaluate_option_quote_and_fill(
        raw_bid=Decimal("2.40"),
        raw_ask=Decimal("2.60"),
        side="SELL",
        order_type="LIMIT",
        limit_price=Decimal("2.35"),
        open_interest=0,
        volume=0,
    )
    assert illiquid_cross_sell.should_fill is True
    assert illiquid_cross_sell.fill_price == Decimal("2.40")
