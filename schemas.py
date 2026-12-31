from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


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
    name: str
    last_trade_price: float
    bid_price: float | None   # what you'd get if you sold now (None = no live bid, e.g. market closed)
    ask_price: float | None   # what you'd pay if you bought now (None = no live ask)
    spread: float | None      # ask − bid: the hidden cost of buying and immediately selling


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
