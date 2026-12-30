import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import TickerLogo from '../components/TickerLogo.jsx'
import { formatCompactNumber, formatMoney, formatSignedMoney, formatSignedPercent } from '../format.js'
import { useMarketScreener } from '../hooks/useMarketScreener.js'

const VALID_VIEWS = new Set(['actives', 'gainers', 'losers'])
const VALID_BY = new Set(['volume', 'trades'])

function formatLastUpdated(isoString) {
  if (!isoString) return ''
  const date = new Date(isoString)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function ScreenerChange({ change, percentChange }) {
  if (percentChange == null && change == null) {
    return <span className="muted">—</span>
  }
  const basis = percentChange ?? change ?? 0
  const direction = basis > 0 ? 'up' : basis < 0 ? 'down' : 'flat'
  const arrow = { up: '▲ ', down: '▼ ', flat: '' }[direction]

  return (
    <span className={`change ${direction}`}>
      {arrow && <span aria-hidden="true">{arrow}</span>}
      {percentChange != null ? formatSignedPercent(percentChange) : formatSignedMoney(change)}
      {percentChange != null && change != null && (
        <span className="screener-subchange"> ({formatSignedMoney(change)})</span>
      )}
    </span>
  )
}

export default function ScreenerPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const rawView = searchParams.get('view')
  const view = VALID_VIEWS.has(rawView) ? rawView : 'actives'
  const rawBy = searchParams.get('by')
  const by = VALID_BY.has(rawBy) ? rawBy : 'volume'

  const [hideLowPriceOrWarrants, setHideLowPriceOrWarrants] = useState(false)
  const [filterText, setFilterText] = useState('')

  const { screener, error, loading, updatedAt, reload } = useMarketScreener({ view, by, top: 25 })

  function selectView(nextView) {
    if (nextView === 'actives') {
      setSearchParams(by === 'trades' ? { view: 'actives', by: 'trades' } : { view: 'actives' })
    } else {
      setSearchParams({ view: nextView })
    }
  }

  function selectBy(nextBy) {
    setSearchParams({ view: 'actives', by: nextBy })
  }

  const allItems = screener?.items ?? []
  const query = filterText.trim().toLowerCase()
  const filteredItems = allItems.filter((item) => {
    if (hideLowPriceOrWarrants && item.is_low_price_or_warrant) {
      return false
    }
    if (query) {
      const symMatch = item.symbol.toLowerCase().includes(query)
      const nameMatch = (item.company_name ?? '').toLowerCase().includes(query)
      return symMatch || nameMatch
    }
    return true
  })
  const hiddenCount = allItems.length - filteredItems.length

  return (
    <div className={loading && screener ? 'screener-page refreshing' : 'screener-page'} aria-busy={loading}>
      <div className="dashboard-header">
        <div className="chart-title-row">
          <h1 className="dashboard-title">Market Screener</h1>
          {screener && (
            <span className={screener.is_stale ? 'chart-badge stale-badge' : 'chart-badge'}>
              {screener.is_stale ? 'STALE CACHE' : 'ALPACA SCREENER'}
            </span>
          )}
        </div>
        <div className="refresh">
          {screener?.last_updated ? (
            <span className="muted">Snapshot {formatLastUpdated(screener.last_updated)}</span>
          ) : updatedAt ? (
            <span className="muted">Updated {updatedAt.toLocaleTimeString()}</span>
          ) : null}
          <button type="button" className="secondary-button" onClick={reload} disabled={loading}>
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
      </div>

      <section className="card news-toolbar">
        <div className="news-toolbar-row">
          <div className="news-segmented" role="group" aria-label="Screener view">
            <button
              type="button"
              aria-pressed={view === 'actives'}
              onClick={() => selectView('actives')}
            >
              Most Active
            </button>
            <button
              type="button"
              aria-pressed={view === 'gainers'}
              onClick={() => selectView('gainers')}
            >
              Top Gainers
            </button>
            <button
              type="button"
              aria-pressed={view === 'losers'}
              onClick={() => selectView('losers')}
            >
              Top Losers
            </button>
          </div>

          {view === 'actives' && (
            <div className="news-segmented" role="group" aria-label="Most active ranking">
              <button
                type="button"
                aria-pressed={by === 'volume'}
                onClick={() => selectBy('volume')}
              >
                By Volume
              </button>
              <button
                type="button"
                aria-pressed={by === 'trades'}
                onClick={() => selectBy('trades')}
              >
                By Trades
              </button>
            </div>
          )}
        </div>

        <div className="news-subbar">
          <div className="screener-filters">
            <input
              type="text"
              className="screener-search-input"
              placeholder="Filter symbol or company…"
              aria-label="Filter screener results"
              value={filterText}
              onChange={(event) => setFilterText(event.target.value)}
            />
            <label className="screener-checkbox">
              <input
                type="checkbox"
                checked={hideLowPriceOrWarrants}
                onChange={(event) => setHideLowPriceOrWarrants(event.target.checked)}
              />
              <span>Hide penny stocks &amp; warrants</span>
            </label>
            {hiddenCount > 0 && (
              <span className="muted">({hiddenCount} hidden)</span>
            )}
          </div>
          {screener?.session_note && (
            <span className="muted">{screener.session_note}</span>
          )}
        </div>
      </section>

      {error && (
        <div className="error news-error-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="secondary-button" onClick={reload}>
            Try again
          </button>
        </div>
      )}

      {screener?.is_stale && (
        <p className="notice">
          Showing cached screener rankings — the live Alpaca screener is temporarily rate-limited or unavailable.
        </p>
      )}

      {!screener && loading ? (
        <section className="card">
          <p className="muted">Loading market screener…</p>
        </section>
      ) : filteredItems.length === 0 && !error ? (
        <section className="card">
          <p className="muted">
            No matching tickers found{hideLowPriceOrWarrants || query ? ' with the current filters.' : '.'}
          </p>
        </section>
      ) : filteredItems.length > 0 ? (
        <section className="card">
          <div className="table-scroll">
            <table className="screener-table">
              <thead>
                <tr>
                  <th scope="col">#</th>
                  <th scope="col">Ticker</th>
                  <th scope="col" className="num">Price</th>
                  <th scope="col" className="num">Day Change</th>
                  <th scope="col" className="num">Volume</th>
                  <th scope="col" className="num">Trades</th>
                  <th scope="col" className="num">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredItems.map((item) => (
                  <tr key={item.symbol}>
                    <td className="rank">{item.rank}</td>
                    <th scope="row">
                      <div className="holding-identity">
                        <TickerLogo symbol={item.symbol} isUsListed={item.is_us_listed} size={28} />
                        <div className="holding-identity-text">
                          <div className="screener-symbol-row">
                            <span className="screener-symbol">{item.symbol}</span>
                            {!item.is_tradable && (
                              <span className="screener-flag">Non-tradable</span>
                            )}
                            {item.is_low_price_or_warrant && (
                              <span className="screener-flag">Low-price / Warrant</span>
                            )}
                          </div>
                          {item.company_name && (
                            <div className="muted screener-company-name">{item.company_name}</div>
                          )}
                        </div>
                      </div>
                    </th>
                    <td className="num">{item.price != null ? formatMoney(item.price) : <span className="muted">—</span>}</td>
                    <td className="num">
                      <ScreenerChange change={item.change} percentChange={item.percent_change} />
                    </td>
                    <td className="num">
                      {item.volume != null ? formatCompactNumber(item.volume) : <span className="muted">—</span>}
                    </td>
                    <td className="num">
                      {item.trade_count != null ? formatCompactNumber(item.trade_count) : <span className="muted">—</span>}
                    </td>
                    <td className="num">
                      <div className="screener-actions">
                        {item.is_tradable ? (
                          <Link
                            to={`/trade?symbol=${encodeURIComponent(item.symbol)}`}
                            className="news-trade-link"
                            title={`Trade ${item.symbol}`}
                          >
                            Trade ↗
                          </Link>
                        ) : (
                          <span className="muted screener-disabled-action">Restricted</span>
                        )}
                        <Link
                          to={`/news?symbol=${encodeURIComponent(item.symbol)}`}
                          className="screener-news-link"
                          title={`View news for ${item.symbol}`}
                        >
                          News
                        </Link>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </div>
  )
}
