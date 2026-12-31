import { Link } from 'react-router-dom'
import { formatQuotePrice } from '../format.js'
import TickerLogo from './TickerLogo.jsx'

function getPricingBadge(quote, isFillable) {
  if (!isFillable) {
    return { label: 'UNFILLABLE', className: 'chart-badge stale-badge' }
  }
  if (quote.pricing_mode === 'synthetic_clamped') {
    const tierSuffix = quote.liquidity_tier ? ` · TIER ${quote.liquidity_tier}` : ''
    return { label: `IEX CLAMPED${tierSuffix}`, className: 'chart-badge' }
  }
  if (quote.pricing_mode === 'live_iex') {
    return { label: 'IEX LIVE', className: 'chart-badge' }
  }
  return null
}

// Live prices for the selected stock: what you'd pay (ask) and what you'd get (bid)
export default function QuotePanel({ symbol, quote, error, loading, updatedAt, onRefresh }) {
  if (error) {
    return (
      <section className="card">
        <h2>{symbol}</h2>
        <p className="error" role="alert">
          {error}
        </p>
      </section>
    )
  }
  if (!quote) {
    return (
      <section className="card">
        <h2>{symbol}</h2>
        <p className="muted">Loading live prices…</p>
      </section>
    )
  }

  const ask = quote.ask ?? quote.ask_price ?? null
  const bid = quote.bid ?? quote.bid_price ?? null
  const lastPrice = quote.last_price ?? quote.last_trade_price ?? null
  const isFillable = quote.is_fillable ?? (bid !== null && ask !== null)
  const badge = getPricingBadge(quote, isFillable)
  const hasRawQuote = quote.raw_iex_bid !== null && quote.raw_iex_bid !== undefined
    || quote.raw_iex_ask !== null && quote.raw_iex_ask !== undefined

  return (
    <section className={loading ? 'card quote stale' : 'card quote'}>
      <div className="quote-header">
        <div className="quote-identity">
          <TickerLogo symbol={quote.symbol} isUsListed size={36} />
          <div>
            <div className="quote-title-row">
              <h2>{quote.symbol}</h2>
              {badge && <span className={badge.className}>{badge.label}</span>}
            </div>
            {quote.name && <p className="company-name">{quote.name}</p>}
          </div>
        </div>
        <div className="refresh">
          {updatedAt && <span className="muted">Updated {updatedAt.toLocaleTimeString()}</span>}
          <Link to={`/news?symbol=${encodeURIComponent(quote.symbol)}`} className="secondary-button quote-news-link">
            News
          </Link>
          <button type="button" className="secondary-button" onClick={onRefresh}>
            Refresh
          </button>
        </div>
      </div>
      <div className="quote-grid">
        <div>
          <div className="stat-label">Buy at (ask)</div>
          <div className="stat-value">{ask !== null ? formatQuotePrice(ask) : '—'}</div>
        </div>
        <div>
          <div className="stat-label">Sell at (bid)</div>
          <div className="stat-value">{bid !== null ? formatQuotePrice(bid) : '—'}</div>
        </div>
        <div>
          <div className="stat-label">Last trade</div>
          <div className="stat-value">{lastPrice !== null ? formatQuotePrice(lastPrice) : '—'}</div>
        </div>
        <div>
          <div className="stat-label">Spread</div>
          <div className="stat-value">
            {quote.spread !== null && quote.spread !== undefined ? formatQuotePrice(quote.spread) : '—'}
          </div>
          {quote.spread_bps !== null && quote.spread_bps !== undefined && (
            <div className="tile-sub muted">{quote.spread_bps.toFixed(2)} bps</div>
          )}
        </div>
      </div>
      {quote.pricing_mode === 'synthetic_clamped' && isFillable && (
        <p className="quote-meta muted">
          Anchored to real-time IEX last trade with Tier {quote.liquidity_tier} spread clamping
          {hasRawQuote && (
            <>
              {' '}
              (raw IEX {quote.raw_iex_bid !== null && quote.raw_iex_bid !== undefined ? formatQuotePrice(quote.raw_iex_bid) : '—'}
              {' / '}
              {quote.raw_iex_ask !== null && quote.raw_iex_ask !== undefined ? formatQuotePrice(quote.raw_iex_ask) : '—'})
            </>
          )}
          .
        </p>
      )}
      {!isFillable && (
        <p className="notice">
          {quote.unfillable_reason ||
            'No live buy or sell price right now — the market may be closed. US stocks trade 9:30am–4pm New York time (2:30pm-9pm GMT), Monday to Friday.'}
        </p>
      )}
    </section>
  )
}