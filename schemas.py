import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator


class UserCreate(BaseModel):
    username: str
    email: EmailStr
    password: str

class UserResponse(BaseModel):
    id: str
    username: str
    email: str
    cash_balance: float

    class Config:
        from_attributes = True

class Token(BaseModel):
    access_token: str
    token_type: str

class TokenData(BaseModel):
    user_id: str | None = None

class TradeRequest(BaseModel):
    symbol: str = Field(..., example="AAPL")
    quantity: Decimal = Field(..., gt=0, decimal_places=6, example=5)  # exact; at most 6 decimal places

class TradeResponse(BaseModel):
    message: str
    symbol: str
    quantity: float
    price_per_share: float
    total_cost: float
    remaining_cash: float

class HoldingResponse(BaseModel):
    symbol: str
    name: str
    quantity: float
    average_buy_price: float
    current_price: float
    market_value: float
    unrealized_profit_loss: float

class PortfolioResponse(BaseModel):
    cash_balance: float
    holdings_value: float
    pending_dividends: float  # owed for past ex-dates, paid into cash on each pay date
    total_equity: float
    daily_pl: float | None = None
    daily_pl_pct: float | None = None
    holdings: list[HoldingResponse]


PortfolioHistoryRange = Literal["1W", "1M", "3M", "YTD", "ALL"]


class PortfolioHistoryPoint(BaseModel):
    date: str
    portfolio_value: float
    cash: float
    invested_value: float
    pending_dividends: float
    benchmark_value: float


class PortfolioHistoryResponse(BaseModel):
    range: PortfolioHistoryRange
    starting_cash: float
    benchmark_symbol: str
    benchmark_start_date: str
    cache_source: Literal["ram", "alpaca"]
    is_stale: bool
    feed_note: str
    points: list[PortfolioHistoryPoint]

class LeaderboardEntry(BaseModel):
    rank: int | None = None
    username: str
    total_equity: float
    return_percent: float
    is_benchmark: bool = False
    benchmark_symbol: str | None = None
    spy_return_since_join_pct: float | None = None
    alpha_vs_sp500_pct: float | None = None
    is_beating_sp500: bool | None = None
    join_date: str | None = None


class BenchmarkSummary(BaseModel):
    symbol: str
    name: str
    anchor_date: str
    starting_cash: float
    current_value: float
    total_return: float
    total_return_pct: float
    analysts_beating_count: int
    total_analysts: int
    beating_pct: float
    methodology_note: str


class LeaderboardResponse(BaseModel):
    my_rank: int
    total_members: int
    cache_source: Literal["live", "ram", "stale"] = "live"
    is_stale: bool = False
    cached_at: str
    benchmark_summary: BenchmarkSummary | None = None
    entries: list[LeaderboardEntry]


class MonteCarloRequest(BaseModel):
    days: int = Field(21, ge=1, le=252, description="Trading days to simulate (21 ≈ 1 month, 252 ≈ 1 year)")
    simulations: int = Field(1000, ge=100, le=10000, description="Number of possible futures to generate")
    seed: int | None = Field(None, description="Set this to get the same results every time")


class ValuePercentiles(BaseModel):
    p5: float
    p25: float
    p50: float
    p75: float
    p95: float


class ProjectionPoint(BaseModel):
    day: int
    p5: float
    p50: float
    p95: float


class MonteCarloResponse(BaseModel):
    method: str
    days: int
    simulations: int
    historical_days_used: int
    starting_value: float
    expected_value: float
    final_value_percentiles: ValuePercentiles
    probability_of_loss: float
    value_at_risk_95: float
    projection: list[ProjectionPoint]
    assumptions: str


class QuoteResponse(BaseModel):
    symbol: str
    name: str = ""
    bid: float | None
    ask: float | None
    last_price: float | None
    spread: float | None
    spread_bps: float | None
    pricing_mode: Literal["live_iex", "synthetic_clamped", "unfillable"]
    liquidity_tier: Literal[1, 2, 3]
    raw_iex_bid: float | None
    raw_iex_ask: float | None
    is_fillable: bool
    unfillable_reason: str | None = None
    feed: Literal["iex"] = "iex"
    # Backward-compatible field names preserved for existing callers
    last_trade_price: float | None
    bid_price: float | None
    ask_price: float | None


class StockSearchResult(BaseModel):
    symbol: str
    name: str
    exchange: str


BarRange = Literal["1D", "1W", "1M", "1Y", "5Y"]


class BarPoint(BaseModel):
    time: int | str
    close: float
    volume: int


class MarketBarsResponse(BaseModel):
    symbol: str
    range: BarRange
    feed: str
    cache_source: Literal["ram", "db", "alpaca"]
    is_delayed: bool
    is_stale: bool
    volume_note: str
    bars: list[BarPoint]


NewsScope = Literal["all", "holdings", "symbol"]


class NewsArticleResponse(BaseModel):
    id: int | str
    headline: str
    summary: str
    source: str
    author: str
    url: str
    image_url: str | None = None
    symbols: list[str]
    us_listed_symbols: list[str] = Field(default_factory=list)
    created_at: str


class MarketNewsResponse(BaseModel):
    scope: NewsScope
    applied_symbols: list[str]
    cache_source: Literal["ram", "alpaca", "none"]
    is_stale: bool
    fetched_at: str
    articles: list[NewsArticleResponse]



ScreenerView = Literal["actives", "gainers", "losers"]
ScreenerActivesBy = Literal["volume", "trades"]


class ScreenerItemResponse(BaseModel):
    rank: int
    symbol: str
    company_name: str | None = None
    price: float | None = None
    change: float | None = None
    percent_change: float | None = None
    prev_close: float | None = None
    volume: int | None = None
    trade_count: int | None = None
    is_us_listed: bool
    is_tradable: bool
    is_low_price_or_warrant: bool = False


class MarketScreenerResponse(BaseModel):
    view: ScreenerView
    by: ScreenerActivesBy | None = None
    last_updated: str
    cache_source: Literal["ram", "alpaca"]
    is_stale: bool
    session_note: str
    items: list[ScreenerItemResponse]


RatingRecommendation = Literal["BUY", "HOLD", "SELL"]
RatingHorizon = Literal["1-month", "Short-term", "Medium-term", "Long-term"]

_SYMBOL_RE = re.compile(r"^[A-Z0-9.\-]{1,12}$")


def _clean_symbol(value: str) -> str:
    cleaned = value.strip().upper()
    if not _SYMBOL_RE.match(cleaned):
        raise ValueError("Symbol must be 1–12 characters (A–Z, 0–9, '.', or '-').")
    return cleaned


def _clean_non_empty(value: str, field_label: str, min_len: int, max_len: int) -> str:
    cleaned = value.strip()
    if len(cleaned) < min_len:
        raise ValueError(f"{field_label} must be at least {min_len} characters.")
    if len(cleaned) > max_len:
        raise ValueError(f"{field_label} must be at most {max_len} characters.")
    return cleaned


class StockRatingCreate(BaseModel):
    symbol: str
    company_name: str
    sector: str
    recommendation: RatingRecommendation
    horizon: RatingHorizon
    comment: str

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, v: str) -> str:
        return _clean_symbol(v)

    @field_validator("company_name")
    @classmethod
    def validate_company_name(cls, v: str) -> str:
        return _clean_non_empty(v, "Company name", 1, 120)

    @field_validator("sector")
    @classmethod
    def validate_sector(cls, v: str) -> str:
        return _clean_non_empty(v, "Sector", 1, 64)

    @field_validator("comment")
    @classmethod
    def validate_comment(cls, v: str) -> str:
        return _clean_non_empty(v, "Comment", 5, 280)


class StockRatingUpdate(BaseModel):
    company_name: str | None = None
    sector: str | None = None
    recommendation: RatingRecommendation | None = None
    horizon: RatingHorizon | None = None
    comment: str | None = None

    @field_validator("company_name")
    @classmethod
    def validate_company_name(cls, v: str | None) -> str | None:
        return None if v is None else _clean_non_empty(v, "Company name", 1, 120)

    @field_validator("sector")
    @classmethod
    def validate_sector(cls, v: str | None) -> str | None:
        return None if v is None else _clean_non_empty(v, "Sector", 1, 64)

    @field_validator("comment")
    @classmethod
    def validate_comment(cls, v: str | None) -> str | None:
        return None if v is None else _clean_non_empty(v, "Comment", 5, 280)


class RatingVoteRequest(BaseModel):
    value: Literal[-1, 0, 1]


class RatingVoteResponse(BaseModel):
    rating_id: int
    upvotes: int
    downvotes: int
    net_score: int
    user_vote: Literal[-1, 0, 1]


class StockRatingItem(BaseModel):
    id: int
    symbol: str
    company_name: str
    sector: str
    is_us_listed: bool
    analyst_id: str
    analyst_name: str
    is_own_rating: bool
    recommendation: RatingRecommendation
    horizon: RatingHorizon
    comment: str
    upvotes: int
    downvotes: int
    net_score: int
    user_vote: Literal[-1, 0, 1]
    created_at: str
    updated_at: str


class StockRatingWriteResponse(BaseModel):
    action: Literal["created", "updated"]
    rating: StockRatingItem


class StockConsensusGroup(BaseModel):
    symbol: str
    company_name: str
    sector: str
    is_us_listed: bool
    rating_count: int
    buy_count: int
    hold_count: int
    sell_count: int
    consensus: RatingRecommendation
    total_upvotes: int
    total_net_score: int
    latest_rating_at: str
    ratings: list[StockRatingItem]


class RatingsSummary(BaseModel):
    total_ratings: int
    total_stocks: int
    buy_count: int
    hold_count: int
    sell_count: int
    buy_pct: float
    hold_pct: float
    sell_pct: float


class RatingsListResponse(BaseModel):
    summary: RatingsSummary
    available_sectors: list[str]
    available_periods: list[str]
    stocks: list[StockConsensusGroup]
    all_ratings: list[StockRatingItem]
