import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMarketNews } from '../hooks/useMarketNews.js'

const MAX_VISIBLE_TICKERS = 8

function formatArticleTime(isoString) {
  const date = new Date(isoString)
  if (Number.isNaN(date.getTime())) {
    return ''
  }
  const diffMinutes = Math.round((Date.now() - date.getTime()) / 60_000)
  const timestamp = date.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
  if (diffMinutes >= 0 && diffMinutes < 60) {
    return `${Math.max(1, diffMinutes)}m ago · ${timestamp}`
  }
  if (diffMinutes >= 60 && diffMinutes < 24 * 60) {
    return `${Math.floor(diffMinutes / 60)}h ago · ${timestamp}`
  }
  return timestamp
}

function TickerFilterForm({ activeSymbol, onApply, onClear }) {
  const [draft, setDraft] = useState(activeSymbol)

  function handleSubmit(event) {
    event.preventDefault()
    const cleaned = draft.trim().toUpperCase()
    onApply(cleaned)
  }

  return (
    <form className="news-ticker-form" onSubmit={handleSubmit}>
      <input
        type="search"
        placeholder="Filter ticker (e.g. NVDA)"
        aria-label="Filter news by ticker"
        maxLength={10}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        autoComplete="off"
      />
      <button type="submit" className="secondary-button">
        Filter
      </button>
      {activeSymbol && (
        <button type="button" className="secondary-button" onClick={onClear}>
          Clear
        </button>
      )}
    </form>
  )
}

function NewsArticleCard({ article, onFilterSymbol }) {
  const [imageFailed, setImageFailed] = useState(false)
  const showImage = Boolean(article.image_url) && !imageFailed
  const visibleSymbols = article.symbols.slice(0, MAX_VISIBLE_TICKERS)

  return (
    <article className="card news-card">
      <div className="news-card-body">
        <div className="news-meta muted">
          {article.source && <span className="news-source">{article.source.toUpperCase()}</span>}
          <span>{formatArticleTime(article.created_at)}</span>
          {article.author && <span>by {article.author}</span>}
        </div>

        <h2 className="news-headline">
          {article.url ? (
            <a href={article.url} target="_blank" rel="noopener noreferrer">
              {article.headline}
            </a>
          ) : (
            article.headline
          )}
        </h2>

        {article.summary && <p className="news-summary muted">{article.summary}</p>}

        {visibleSymbols.length > 0 && (
          <div className="news-tickers" aria-label="Mentioned stocks">
            {visibleSymbols.map((sym) => (
              <span key={sym} className="news-ticker-group">
                <button
                  type="button"
                  className="news-ticker-filter"
                  title={`Filter news by ${sym}`}
                  onClick={() => onFilterSymbol(sym)}
                >
                  {sym}
                </button>
                <Link
                  to={`/trade?symbol=${encodeURIComponent(sym)}`}
                  className="news-ticker-trade"
                  title={`Trade ${sym}`}
                >
                  Trade ↗
                </Link>
              </span>
            ))}
          </div>
        )}
      </div>

      {showImage && (
        <img
          className="news-thumb"
          src={article.image_url}
          alt=""
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setImageFailed(true)}
        />
      )}
    </article>
  )
}

export default function NewsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const rawScope = searchParams.get('scope') === 'holdings' ? 'holdings' : 'all'
  const activeSymbol = searchParams.get('symbol')?.trim().toUpperCase() ?? ''

  const { news, error, loading, updatedAt, reload } = useMarketNews({
    scope: rawScope,
    symbol: activeSymbol || null,
  })

  function selectScope(nextScope) {
    setSearchParams(nextScope === 'holdings' ? { scope: 'holdings' } : {})
  }

  function applySymbolFilter(nextSymbol) {
    if (!nextSymbol) {
      selectScope(rawScope)
      return
    }
    const next = { symbol: nextSymbol }
    if (rawScope === 'holdings') {
      next.scope = 'holdings'
    }
    setSearchParams(next)
  }

  const articles = news?.articles ?? []
  const appliedSymbols = news?.applied_symbols ?? []
  const noHoldings = rawScope === 'holdings' && !activeSymbol && news?.cache_source === 'none'

  return (
    <div className={loading && news ? 'news-page refreshing' : 'news-page'} aria-busy={loading}>
      <div className="dashboard-header">
        <div className="chart-title-row">
          <h1 className="dashboard-title">Market News</h1>
          {news && (
            <span className={news.is_stale ? 'chart-badge stale-badge' : 'chart-badge'}>
              {news.is_stale ? 'STALE CACHE' : 'ALPACA NEWS'}
            </span>
          )}
        </div>
        <div className="refresh">
          {updatedAt && <span className="muted">Updated {updatedAt.toLocaleTimeString()}</span>}
          <button type="button" className="secondary-button" onClick={reload} disabled={loading}>
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
      </div>

      <section className="card news-toolbar">
        <div className="news-toolbar-row">
          <div className="side-toggle news-scope-toggle" role="group" aria-label="News scope">
            <button
              type="button"
              aria-pressed={!activeSymbol && rawScope === 'all'}
              onClick={() => selectScope('all')}
            >
              All Market News
            </button>
            <button
              type="button"
              aria-pressed={!activeSymbol && rawScope === 'holdings'}
              onClick={() => selectScope('holdings')}
            >
              My Holdings
            </button>
          </div>

          <TickerFilterForm
            key={activeSymbol || 'none'}
            activeSymbol={activeSymbol}
            onApply={applySymbolFilter}
            onClear={() => selectScope(rawScope)}
          />
        </div>

        {activeSymbol && (
          <div className="news-active-filter">
            <span>
              Showing news for <strong>{activeSymbol}</strong>
            </span>
            <Link to={`/trade?symbol=${encodeURIComponent(activeSymbol)}`} className="secondary-button news-trade-cta">
              Trade {activeSymbol} →
            </Link>
          </div>
        )}

        {!activeSymbol && rawScope === 'holdings' && appliedSymbols.length > 0 && (
          <div className="news-holdings-bar muted">
            <span>Tracking holdings:</span>
            {appliedSymbols.map((sym) => (
              <button
                key={sym}
                type="button"
                className="news-holding-chip"
                onClick={() => applySymbolFilter(sym)}
              >
                {sym}
              </button>
            ))}
          </div>
        )}
      </section>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {news?.is_stale && (
        <p className="notice">
          Showing recently cached headlines — the live news feed is temporarily rate-limited or unavailable.
        </p>
      )}

      {noHoldings ? (
        <section className="card">
          <p className="muted">
            You don’t hold any active stock positions yet.{' '}
            <Link to="/trade">Make a trade</Link> to see news tailored to your portfolio, or view{' '}
            <button type="button" className="link-button" onClick={() => selectScope('all')}>
              All Market News
            </button>
            .
          </p>
        </section>
      ) : !news && loading ? (
        <p className="muted">Loading market news…</p>
      ) : articles.length === 0 && !error ? (
        <section className="card">
          <p className="muted">
            No recent news articles found{activeSymbol ? ` for ${activeSymbol}` : ''}.
          </p>
        </section>
      ) : (
        <div className="news-list">
          {articles.map((article) => (
            <NewsArticleCard
              key={article.id}
              article={article}
              onFilterSymbol={applySymbolFilter}
            />
          ))}
        </div>
      )}
    </div>
  )
}
