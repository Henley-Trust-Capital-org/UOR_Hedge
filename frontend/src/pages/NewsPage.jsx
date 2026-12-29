import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMarketNews } from '../hooks/useMarketNews.js'
import { getLogoUrl, redactLogoUrl } from '../utils/logos.js'

const MAX_VISIBLE_TICKERS = 6
const MAX_TRENDING_TICKERS = 6
const SKELETON_KEYS = ['s1', 's2', 's3', 's4']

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

function computeTopMentionedTickers(articles) {
  const counts = new Map()
  for (const article of articles) {
    for (const sym of article.symbols) {
      counts.set(sym, (counts.get(sym) ?? 0) + 1)
    }
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, MAX_TRENDING_TICKERS)
    .map(([sym]) => sym)
}

function SearchIcon() {
  return (
    <svg className="news-search-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <circle cx="7" cy="7" r="4.8" stroke="currentColor" strokeWidth="1.5" />
      <path d="M10.7 10.7L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  )
}

function EditorialFallbackTile({ symbol, source }) {
  return (
    <div className="news-editorial-tile" aria-hidden="true">
      <span className="news-editorial-tag">{source || 'EQUITY WIRE'}</span>
      <span className="news-editorial-symbol">{symbol || 'MARKET'}</span>
      <svg className="news-editorial-motif" viewBox="0 0 60 32" fill="none">
        <path
          d="M2 26L15 19L26 22L41 10L58 5"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path d="M2 30H58" stroke="currentColor" strokeWidth="1" strokeDasharray="2 3" />
      </svg>
    </div>
  )
}

function NewsSkeletonList() {
  return (
    <div className="news-list" aria-hidden="true">
      {SKELETON_KEYS.map((key) => (
        <div key={key} className="card news-card">
          <div className="news-card-body">
            <div className="news-skeleton-line news-skeleton-meta" />
            <div className="news-skeleton-line news-skeleton-title" />
            <div className="news-skeleton-line news-skeleton-body" />
            <div className="news-skeleton-line news-skeleton-tags" />
          </div>
          <div className="news-skeleton-media" />
        </div>
      ))}
    </div>
  )
}

function TickerFilterForm({ activeSymbol, onApply, onClear }) {
  const [draft, setDraft] = useState(activeSymbol)

  function handleSubmit(event) {
    event.preventDefault()
    onApply(draft.trim().toUpperCase())
  }

  function handleClearInput() {
    setDraft('')
    if (activeSymbol) {
      onClear()
    }
  }

  return (
    <form className="news-ticker-form" onSubmit={handleSubmit}>
      <div className="news-search-box">
        <SearchIcon />
        <input
          type="text"
          placeholder="Filter ticker (e.g. NVDA)"
          aria-label="Filter news by ticker"
          maxLength={10}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          autoComplete="off"
        />
        {(draft || activeSymbol) && (
          <button
            type="button"
            className="news-clear-input"
            aria-label="Clear ticker filter"
            title="Clear ticker filter"
            onClick={handleClearInput}
          >
            ×
          </button>
        )}
      </div>
      <button type="submit" className="news-filter-btn">
        Filter
      </button>
    </form>
  )
}

function NewsArticleCard({ article, activeSymbol, onFilterSymbol }) {
  const [failedPhotoUrl, setFailedPhotoUrl] = useState(null)
  const [failedLogoUrl, setFailedLogoUrl] = useState(null)
  const visibleSymbols = article.symbols.slice(0, MAX_VISIBLE_TICKERS)
  const primarySymbol = (activeSymbol && article.symbols.includes(activeSymbol))
    ? activeSymbol
    : (article.symbols[0] ?? '')

  const isPrimaryUsListed = Boolean(primarySymbol && article.us_listed_symbols?.includes(primarySymbol))
  const logoUrl = primarySymbol
    ? getLogoUrl({ symbol: primarySymbol, isUsListed: isPrimaryUsListed, size: 128 })
    : null

  const hasArticlePhoto = Boolean(article.image_url) && failedPhotoUrl !== article.image_url
  const hasCompanyLogo = !hasArticlePhoto && Boolean(logoUrl) && failedLogoUrl !== logoUrl

  return (
    <article className="card news-card">
      <div className="news-card-body">
        <div className="news-meta">
          {article.source && <span className="news-source">{article.source.toUpperCase()}</span>}
          <span>{formatArticleTime(article.created_at)}</span>
          {article.author && <span>· {article.author}</span>}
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

        {article.summary && <p className="news-summary">{article.summary}</p>}

        {visibleSymbols.length > 0 && (
          <div className="news-actions-row">
            <div className="news-tickers" aria-label="Mentioned stocks">
              {visibleSymbols.map((sym) => (
                <button
                  key={sym}
                  type="button"
                  className={sym === activeSymbol ? 'news-ticker-pill active' : 'news-ticker-pill'}
                  title={`Filter news by ${sym}`}
                  onClick={() => onFilterSymbol(sym)}
                >
                  {sym}
                </button>
              ))}
            </div>
            {primarySymbol && (
              <Link
                to={`/trade?symbol=${encodeURIComponent(primarySymbol)}`}
                className="news-trade-link"
                title={`Open ${primarySymbol} on Trade Execution`}
              >
                Trade {primarySymbol} ↗
              </Link>
            )}
          </div>
        )}
      </div>

      <div className={hasArticlePhoto ? 'news-media' : 'news-media is-fallback'}>
        {hasArticlePhoto ? (
          <img
            className="news-thumb-img"
            src={article.image_url}
            alt=""
            loading="lazy"
            referrerPolicy="no-referrer"
            onError={() => setFailedPhotoUrl(article.image_url)}
          />
        ) : hasCompanyLogo ? (
          <div className="news-logo-tile" aria-hidden="true">
            <img
              className="news-logo-tile-img"
              src={logoUrl}
              alt=""
              loading="lazy"
              onError={() => {
                if (import.meta.env.DEV) {
                  console.warn(`[NewsPage] Failed to load Logo.dev image for ${primarySymbol}: ${redactLogoUrl(logoUrl)}`)
                }
                setFailedLogoUrl(logoUrl)
              }}
            />
            <span className="news-logo-tile-caption">{primarySymbol}</span>
          </div>
        ) : (
          <EditorialFallbackTile symbol={primarySymbol} source={article.source} />
        )}
      </div>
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
  const quickSymbols = rawScope === 'holdings'
    ? appliedSymbols
    : computeTopMentionedTickers(articles)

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
          <div className="news-segmented" role="group" aria-label="News scope">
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

        {activeSymbol ? (
          <div className="news-subbar">
            <div className="news-subbar-chips">
              <span className="muted">Active filter:</span>
              <span className="news-active-chip">
                {activeSymbol}
                <button
                  type="button"
                  aria-label={`Remove ${activeSymbol} filter`}
                  onClick={() => selectScope(rawScope)}
                >
                  ×
                </button>
              </span>
            </div>
            <Link to={`/trade?symbol=${encodeURIComponent(activeSymbol)}`} className="news-trade-cta">
              Trade {activeSymbol} ↗
            </Link>
          </div>
        ) : quickSymbols.length > 0 ? (
          <div className="news-subbar">
            <div className="news-subbar-chips">
              <span className="muted">
                {rawScope === 'holdings' ? 'Holdings:' : 'In this feed:'}
              </span>
              {quickSymbols.map((sym) => (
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
          </div>
        ) : null}
      </section>

      {error && (
        <div className="error news-error-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="secondary-button" onClick={reload}>
            Try again
          </button>
        </div>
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
        <NewsSkeletonList />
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
              activeSymbol={activeSymbol}
              onFilterSymbol={applySymbolFilter}
            />
          ))}
        </div>
      )}
    </div>
  )
}
