import { Fragment, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/useAuth.js'
import TickerLogo from '../components/TickerLogo.jsx'
import { useRatings } from '../hooks/useRatings.js'
import { useStockSearch } from '../hooks/useStockSearch.js'

const DEFAULT_SECTORS = [
  'AI & Semis',
  'Cloud & Tech',
  'Big Tech',
  'US Banks',
  'Cybersecurity',
  'Healthcare',
  'Consumer',
  'Energy',
  'Industrials',
  'Macro / ETFs',
  'Other',
]

const HORIZONS = ['1-month', 'Short-term', 'Medium-term', 'Long-term']

const REC_META = {
  BUY: { label: 'BUY', glyph: '▲', className: 'buy' },
  HOLD: { label: 'HOLD', glyph: '—', className: 'hold' },
  SELL: { label: 'SELL', glyph: '▼', className: 'sell' },
}

function formatShortDate(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

function formatPeriodLabel(ym) {
  const [year, month] = ym.split('-')
  const d = new Date(Number(year), Number(month) - 1, 1)
  if (Number.isNaN(d.getTime())) return ym
  return d.toLocaleDateString(undefined, { month: 'short', year: 'numeric' })
}

function formatCoverage(stock) {
  const parts = []
  if (stock.buy_count > 0) parts.push(`${stock.buy_count} Buy`)
  if (stock.hold_count > 0) parts.push(`${stock.hold_count} Hold`)
  if (stock.sell_count > 0) parts.push(`${stock.sell_count} Sell`)
  const countWord = stock.rating_count === 1 ? 'rating' : 'ratings'
  return `${stock.rating_count} ${countWord}${parts.length ? ` · ${parts.join(' · ')}` : ''}`
}

function RecommendationBadge({ recommendation }) {
  const meta = REC_META[recommendation] ?? REC_META.HOLD
  return (
    <span className={`ratings-badge ${meta.className}`}>
      <span aria-hidden="true">{meta.glyph}</span> {meta.label}
    </span>
  )
}

function VoteControl({ rating, onVote }) {
  const tooltip = rating.is_own_rating
    ? 'You cannot vote on your own rating'
    : `${rating.upvotes} ${rating.upvotes === 1 ? 'upvote' : 'upvotes'} · ${rating.downvotes} ${
        rating.downvotes === 1 ? 'downvote' : 'downvotes'
      }`

  return (
    <div
      className={`ratings-vote-pill ${rating.is_own_rating ? 'is-own' : ''}`}
      title={tooltip}
      aria-label={`Score ${rating.net_score}. ${tooltip}`}
    >
      <button
        type="button"
        className={`ratings-vote-btn up ${rating.user_vote === 1 ? 'active' : ''}`}
        disabled={rating.is_own_rating}
        aria-label="Upvote rating"
        aria-pressed={rating.user_vote === 1}
        onClick={() => onVote(rating.id, 1, rating.user_vote)}
      >
        ▲
      </button>
      <span
        className={`ratings-vote-score ${
          rating.net_score > 0 ? 'pos' : rating.net_score < 0 ? 'neg' : ''
        }`}
      >
        {rating.net_score}
      </span>
      <button
        type="button"
        className={`ratings-vote-btn down ${rating.user_vote === -1 ? 'active' : ''}`}
        disabled={rating.is_own_rating}
        aria-label="Downvote rating"
        aria-pressed={rating.user_vote === -1}
        onClick={() => onVote(rating.id, -1, rating.user_vote)}
      >
        ▼
      </button>
    </div>
  )
}

function AnalystRatingCard({
  rating,
  isTopVoted,
  showTicker,
  onVote,
  onEdit,
  onDelete,
  confirmDeleteId,
  setConfirmDeleteId,
  deletingId,
}) {
  const isConfirming = confirmDeleteId === rating.id
  const isDeleting = deletingId === rating.id

  return (
    <article className="ratings-analyst-card">
      <VoteControl rating={rating} onVote={onVote} />

      <div className="ratings-analyst-body">
        <div className="ratings-analyst-meta">
          {showTicker && (
            <span className="ratings-inline-ticker">
              <TickerLogo symbol={rating.symbol} isUsListed={rating.is_us_listed} size={22} />
              <strong>{rating.symbol}</strong>
              <span className="muted">{rating.company_name}</span>
            </span>
          )}
          <span className="ratings-analyst-name">{rating.analyst_name}</span>
          <RecommendationBadge recommendation={rating.recommendation} />
          <span className="ratings-horizon-chip">{rating.horizon}</span>
          {isTopVoted && rating.net_score > 0 && (
            <span className="ratings-top-tag">#1 Top Voted</span>
          )}
          <span className="ratings-date">{formatShortDate(rating.created_at)}</span>

          <div className="ratings-card-actions">
            {showTicker && rating.is_us_listed && (
              <Link to={`/trade?symbol=${encodeURIComponent(rating.symbol)}`} className="ratings-trade-link">
                Trade ↗
              </Link>
            )}
            {rating.is_own_rating && (
              <>
                <button type="button" className="ratings-text-btn" onClick={() => onEdit(rating)}>
                  Edit
                </button>
                {isConfirming ? (
                  <span className="ratings-delete-confirm">
                    <button
                      type="button"
                      className="ratings-text-btn danger"
                      disabled={isDeleting}
                      onClick={() => onDelete(rating.id)}
                    >
                      {isDeleting ? 'Deleting…' : 'Confirm'}
                    </button>
                    <button
                      type="button"
                      className="ratings-text-btn"
                      disabled={isDeleting}
                      onClick={() => setConfirmDeleteId(null)}
                    >
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    className="ratings-text-btn danger"
                    onClick={() => setConfirmDeleteId(rating.id)}
                  >
                    Delete
                  </button>
                )}
              </>
            )}
          </div>
        </div>

        <p className="ratings-comment-text">{rating.comment}</p>
      </div>
    </article>
  )
}

export default function RatingsPage() {
  const { user } = useAuth()

  // View & filters
  const [viewMode, setViewMode] = useState('stocks')
  const [search, setSearch] = useState('')
  const [recommendationFilter, setRecommendationFilter] = useState('ALL')
  const [sectorFilter, setSectorFilter] = useState('ALL')
  const [periodFilter, setPeriodFilter] = useState('all')
  const [showAllStocks, setShowAllStocks] = useState(false)
  const [expandedSymbols, setExpandedSymbols] = useState(null)

  // Right-hand submission / edit form state
  const [editingRating, setEditingRating] = useState(null)
  const [symbolInput, setSymbolInput] = useState('')
  const [companyName, setCompanyName] = useState('')
  const [sector, setSector] = useState(DEFAULT_SECTORS[0])
  const [horizon, setHorizon] = useState('Medium-term')
  const [recommendation, setRecommendation] = useState('BUY')
  const [comment, setComment] = useState('')
  const [tickerDropdownOpen, setTickerDropdownOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState('')
  const [formSuccess, setFormSuccess] = useState('')
  const [confirmDeleteId, setConfirmDeleteId] = useState(null)
  const [deletingId, setDeletingId] = useState(null)

  const {
    data,
    loading,
    error,
    voteError,
    reload,
    createOrUpdateRating,
    updateRating,
    deleteRating,
    castVote,
  } = useRatings({
    search,
    recommendation: recommendationFilter,
    sector: sectorFilter,
    period: periodFilter,
  })

  const { results: tickerSuggestions, searching: searchingTickers } = useStockSearch(
    editingRating ? '' : symbolInput,
  )

  const effectiveExpandedSymbols = useMemo(() => {
    if (expandedSymbols !== null) return expandedSymbols
    const firstSymbol = data?.stocks?.[0]?.symbol
    return firstSymbol ? new Set([firstSymbol]) : new Set()
  }, [expandedSymbols, data])

  const sectorOptions = useMemo(() => {
    const merged = new Set(DEFAULT_SECTORS)
    for (const s of data?.available_sectors ?? []) {
      merged.add(s)
    }
    return Array.from(merged)
  }, [data])

  const ownExistingForSymbol = useMemo(() => {
    const clean = symbolInput.trim().toUpperCase()
    if (!clean || editingRating || !data?.all_ratings) return null
    return data.all_ratings.find((r) => r.is_own_rating && r.symbol === clean) ?? null
  }, [symbolInput, editingRating, data])

  const summary = data?.summary ?? {
    total_ratings: 0,
    total_stocks: 0,
    buy_count: 0,
    hold_count: 0,
    sell_count: 0,
    buy_pct: 0,
    hold_pct: 0,
    sell_pct: 0,
  }

  const stocks = data?.stocks ?? []
  const visibleStocks = showAllStocks ? stocks : stocks.slice(0, 10)
  const allRatings = data?.all_ratings ?? []

  function toggleExpand(sym) {
    setExpandedSymbols((prev) => {
      const base = prev ?? effectiveExpandedSymbols
      const next = new Set(base)
      if (next.has(sym)) {
        next.delete(sym)
      } else {
        next.add(sym)
      }
      return next
    })
  }

  function startEdit(rating) {
    setEditingRating(rating)
    setSymbolInput(rating.symbol)
    setCompanyName(rating.company_name)
    setSector(rating.sector)
    setHorizon(rating.horizon)
    setRecommendation(rating.recommendation)
    setComment(rating.comment)
    setTickerDropdownOpen(false)
    setFormError('')
    setFormSuccess('')
  }

  function resetForm() {
    setEditingRating(null)
    setSymbolInput('')
    setCompanyName('')
    setSector(DEFAULT_SECTORS[0])
    setHorizon('Medium-term')
    setRecommendation('BUY')
    setComment('')
    setTickerDropdownOpen(false)
    setFormError('')
  }

  async function handleSubmit(event) {
    event.preventDefault()
    setFormError('')
    setFormSuccess('')

    const cleanSym = symbolInput.trim().toUpperCase()
    const cleanCompany = companyName.trim()
    const cleanComment = comment.trim()

    if (!editingRating && !/^[A-Z0-9.-]{1,12}$/.test(cleanSym)) {
      setFormError('Enter a valid ticker symbol (1–12 characters, e.g. NVDA).')
      return
    }
    if (!cleanCompany) {
      setFormError('Company name is required.')
      return
    }
    if (cleanComment.length < 5) {
      setFormError('Justification comment must be at least 5 characters.')
      return
    }

    setSubmitting(true)
    try {
      if (editingRating) {
        await updateRating(editingRating.id, {
          company_name: cleanCompany,
          sector,
          recommendation,
          horizon,
          comment: cleanComment,
        })
        setFormSuccess(`Updated your ${editingRating.symbol} rating.`)
        resetForm()
      } else {
        const res = await createOrUpdateRating({
          symbol: cleanSym,
          company_name: cleanCompany,
          sector,
          recommendation,
          horizon,
          comment: cleanComment,
        })
        setFormSuccess(
          res.action === 'updated'
            ? `Updated your existing ${cleanSym} rating.`
            : `Published ${recommendation} rating for ${cleanSym}.`,
        )
        setExpandedSymbols((prev) => new Set(prev ?? effectiveExpandedSymbols).add(cleanSym))
        resetForm()
      }
    } catch (err) {
      setFormError(err.message || 'Could not save rating.')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleDelete(ratingId) {
    setDeletingId(ratingId)
    try {
      await deleteRating(ratingId)
      if (editingRating?.id === ratingId) {
        resetForm()
      }
      setConfirmDeleteId(null)
    } catch (err) {
      setFormError(err.message || 'Could not delete rating.')
    } finally {
      setDeletingId(null)
    }
  }

  return (
    <div className="ratings-page">
      <div className="ratings-header">
        <div>
          <div className="ratings-eyebrow">EQUITY RESEARCH PLATFORM</div>
          <h1 className="ratings-title">Stock Ratings &amp; Consensus</h1>
          <p className="ratings-subtitle">
            Publish Buy, Hold, and Sell calls with short justifying comments
          </p>
        </div>

        <div className="ratings-segmented" role="group" aria-label="Ratings view mode">
          <button
            type="button"
            className={viewMode === 'stocks' ? 'active' : ''}
            aria-pressed={viewMode === 'stocks'}
            onClick={() => setViewMode('stocks')}
          >
            By Stock
          </button>
          <button
            type="button"
            className={viewMode === 'all' ? 'active' : ''}
            aria-pressed={viewMode === 'all'}
            onClick={() => setViewMode('all')}
          >
            All Ratings
          </button>
        </div>
      </div>

      <div className="ratings-workspace">
        <div className="ratings-left">
          {/* 3 Consensus KPI Cards */}
          <div className="ratings-kpi-row">
            <div className="ratings-kpi-card buy">
              <div className="ratings-kpi-label">
                <span aria-hidden="true">▲</span> BUY
              </div>
              <div className="ratings-kpi-values">
                <span className="ratings-kpi-count">{summary.buy_count}</span>
                <span className="ratings-kpi-pct">{summary.buy_pct.toFixed(1)}%</span>
              </div>
            </div>

            <div className="ratings-kpi-card hold">
              <div className="ratings-kpi-label">
                <span aria-hidden="true">—</span> HOLD
              </div>
              <div className="ratings-kpi-values">
                <span className="ratings-kpi-count">{summary.hold_count}</span>
                <span className="ratings-kpi-pct">{summary.hold_pct.toFixed(1)}%</span>
              </div>
            </div>

            <div className="ratings-kpi-card sell">
              <div className="ratings-kpi-label">
                <span aria-hidden="true">▼</span> SELL
              </div>
              <div className="ratings-kpi-values">
                <span className="ratings-kpi-count">{summary.sell_count}</span>
                <span className="ratings-kpi-pct">{summary.sell_pct.toFixed(1)}%</span>
              </div>
            </div>
          </div>

          {/* Proportional Distribution Bar */}
          <div
            className="ratings-dist-bar"
            role="img"
            aria-label={`Consensus distribution: ${summary.buy_pct}% Buy, ${summary.hold_pct}% Hold, ${summary.sell_pct}% Sell`}
          >
            {summary.total_ratings > 0 ? (
              <>
                {summary.buy_pct > 0 && (
                  <span className="seg buy" style={{ width: `${summary.buy_pct}%` }} />
                )}
                {summary.hold_pct > 0 && (
                  <span className="seg hold" style={{ width: `${summary.hold_pct}%` }} />
                )}
                {summary.sell_pct > 0 && (
                  <span className="seg sell" style={{ width: `${summary.sell_pct}%` }} />
                )}
              </>
            ) : (
              <span className="seg empty" style={{ width: '100%' }} />
            )}
          </div>

          {/* Search & Filter Bar */}
          <section className="card ratings-filter-bar">
            <div className="ratings-search-wrap">
              <span className="ratings-search-icon" aria-hidden="true">
                ⌕
              </span>
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search ticker, company, or analyst..."
                aria-label="Search ratings"
              />
            </div>

            <select
              value={recommendationFilter}
              onChange={(e) => setRecommendationFilter(e.target.value)}
              aria-label="Filter by recommendation"
            >
              <option value="ALL">All Ratings</option>
              <option value="BUY">Buy</option>
              <option value="HOLD">Hold</option>
              <option value="SELL">Sell</option>
            </select>

            <select
              value={sectorFilter}
              onChange={(e) => setSectorFilter(e.target.value)}
              aria-label="Filter by sector"
            >
              <option value="ALL">All Sectors</option>
              {sectorOptions.map((sec) => (
                <option key={sec} value={sec}>
                  {sec}
                </option>
              ))}
            </select>

            <select
              value={periodFilter}
              onChange={(e) => setPeriodFilter(e.target.value)}
              aria-label="Filter by time period"
            >
              <option value="all">All Time</option>
              <option value="30d">Last 30 Days</option>
              <option value="90d">Last 90 Days</option>
              {(data?.available_periods ?? []).map((ym) => (
                <option key={ym} value={ym}>
                  {formatPeriodLabel(ym)}
                </option>
              ))}
            </select>
          </section>

          {error && (
            <div className="error ratings-error-banner" role="alert">
              <span>{error}</span>
              <button type="button" className="secondary-button" onClick={reload}>
                Retry
              </button>
            </div>
          )}

          {voteError && (
            <div className="error" role="alert">
              {voteError}
            </div>
          )}

          {loading && !data ? (
            <section className="card ratings-skeleton" aria-busy="true">
              <div className="skeleton-line" />
              <div className="skeleton-line" />
              <div className="skeleton-line" />
            </section>
          ) : viewMode === 'stocks' ? (
            <section className="ratings-table-card">
              {stocks.length === 0 ? (
                <div className="ratings-empty-state">
                  {search || recommendationFilter !== 'ALL' || sectorFilter !== 'ALL' || periodFilter !== 'all'
                    ? 'No ratings match your current filters.'
                    : 'No analyst ratings published yet — be the first to post a call on the right.'}
                </div>
              ) : (
                <>
                  <div className="ratings-table-scroll">
                    <table className="ratings-table">
                      <thead>
                        <tr>
                          <th>TICKER</th>
                          <th>COMPANY</th>
                          <th>SECTOR</th>
                          <th>COVERAGE</th>
                          <th>CONSENSUS</th>
                        </tr>
                      </thead>
                      <tbody>
                        {visibleStocks.map((stock) => {
                          const isExpanded = effectiveExpandedSymbols.has(stock.symbol)
                          return (
                            <Fragment key={stock.symbol}>
                              <tr
                                className={`ratings-stock-row ${isExpanded ? 'expanded' : ''}`}
                                onClick={() => toggleExpand(stock.symbol)}
                              >
                                <td>
                                  <div className="ratings-ticker-cell">
                                    <span className="ratings-chevron" aria-hidden="true">
                                      {isExpanded ? '▾' : '▸'}
                                    </span>
                                    <TickerLogo
                                      symbol={stock.symbol}
                                      isUsListed={stock.is_us_listed}
                                      size={26}
                                    />
                                    <strong className="ratings-symbol">{stock.symbol}</strong>
                                  </div>
                                </td>
                                <td className="ratings-company-cell">{stock.company_name}</td>
                                <td className="ratings-sector-cell">{stock.sector}</td>
                                <td className="ratings-coverage-cell">{formatCoverage(stock)}</td>
                                <td>
                                  <div className="ratings-consensus-cell">
                                    <RecommendationBadge recommendation={stock.consensus} />
                                    {stock.is_us_listed && (
                                      <Link
                                        to={`/trade?symbol=${encodeURIComponent(stock.symbol)}`}
                                        className="ratings-trade-link"
                                        onClick={(e) => e.stopPropagation()}
                                      >
                                        Trade ↗
                                      </Link>
                                    )}
                                  </div>
                                </td>
                              </tr>

                              {isExpanded && (
                                <tr className="ratings-drawer-row">
                                  <td colSpan={5}>
                                    <div className="ratings-drawer">
                                      {stock.ratings.map((rating, idx) => (
                                        <AnalystRatingCard
                                          key={rating.id}
                                          rating={rating}
                                          isTopVoted={idx === 0}
                                          showTicker={false}
                                          onVote={castVote}
                                          onEdit={startEdit}
                                          onDelete={handleDelete}
                                          confirmDeleteId={confirmDeleteId}
                                          setConfirmDeleteId={setConfirmDeleteId}
                                          deletingId={deletingId}
                                        />
                                      ))}
                                    </div>
                                  </td>
                                </tr>
                              )}
                            </Fragment>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>

                  <div className="ratings-table-footer">
                    <div className="ratings-footer-count">
                      Showing {visibleStocks.length} of {stocks.length}{' '}
                      {stocks.length === 1 ? 'stock' : 'stocks'}
                      {stocks.length > 10 && (
                        <button
                          type="button"
                          className="link-button ratings-view-all-btn"
                          onClick={() => setShowAllStocks((prev) => !prev)}
                        >
                          {showAllStocks ? 'Show top 10' : `View all ${stocks.length}`}
                        </button>
                      )}
                    </div>
                    <div className="ratings-legend">
                      <span className="buy">▲ BUY Outperform</span>
                      <span>·</span>
                      <span className="hold">— HOLD Fairly priced</span>
                      <span>·</span>
                      <span className="sell">▼ SELL Underperform</span>
                    </div>
                  </div>
                </>
              )}
            </section>
          ) : (
            <section className="ratings-all-list">
              {allRatings.length === 0 ? (
                <div className="card ratings-empty-state">
                  {search || recommendationFilter !== 'ALL' || sectorFilter !== 'ALL' || periodFilter !== 'all'
                    ? 'No ratings match your current filters.'
                    : 'No analyst ratings published yet — be the first to post a call on the right.'}
                </div>
              ) : (
                allRatings.map((rating, idx) => (
                  <AnalystRatingCard
                    key={rating.id}
                    rating={rating}
                    isTopVoted={idx === 0}
                    showTicker
                    onVote={castVote}
                    onEdit={startEdit}
                    onDelete={handleDelete}
                    confirmDeleteId={confirmDeleteId}
                    setConfirmDeleteId={setConfirmDeleteId}
                    deletingId={deletingId}
                  />
                ))
              )}
            </section>
          )}
        </div>

        {/* Right Column: Create / Edit Rating Form */}
        <aside className="ratings-right">
          <section className="card ratings-form-card">
            <div className="ratings-form-accent" />
            <div className="ratings-form-header">
              <div className="ratings-eyebrow">ANALYST SUBMISSION</div>
              <div className="ratings-form-title-row">
                <h2>{editingRating ? 'Edit Your Rating' : 'Create New Rating'}</h2>
                {editingRating && (
                  <button type="button" className="link-button" onClick={resetForm}>
                    Cancel edit
                  </button>
                )}
              </div>
              <p className="muted ratings-form-subtitle">
                Add a recommendation to the live consensus table.
              </p>
            </div>

            <form onSubmit={handleSubmit} className="ratings-form">
              <div className="ratings-field">
                <span className="ratings-field-label">ANALYST</span>
                <div className="ratings-analyst-readonly">
                  <span>{user?.username ?? 'Analyst'}</span>
                  <span className="ratings-verified-chip">Verified analyst</span>
                </div>
              </div>

              <div className="ratings-two-col">
                <div className="ratings-field ratings-ticker-wrap">
                  <label htmlFor="rating-ticker">TICKER</label>
                  <input
                    id="rating-ticker"
                    type="text"
                    value={symbolInput}
                    disabled={Boolean(editingRating)}
                    placeholder="NVDA"
                    maxLength={12}
                    autoComplete="off"
                    onFocus={() => setTickerDropdownOpen(true)}
                    onBlur={() => setTimeout(() => setTickerDropdownOpen(false), 150)}
                    onChange={(e) => {
                      setSymbolInput(e.target.value.toUpperCase())
                      setTickerDropdownOpen(true)
                    }}
                  />
                  {!editingRating &&
                    tickerDropdownOpen &&
                    symbolInput.trim().length > 0 &&
                    (tickerSuggestions.length > 0 || searchingTickers) && (
                      <ul className="ratings-ticker-dropdown" role="listbox">
                        {searchingTickers && tickerSuggestions.length === 0 ? (
                          <li className="ratings-ticker-option muted">Searching…</li>
                        ) : (
                          tickerSuggestions.map((item) => (
                            <li key={item.symbol}>
                              <button
                                type="button"
                                className="ratings-ticker-option"
                                onMouseDown={(e) => {
                                  e.preventDefault()
                                  setSymbolInput(item.symbol)
                                  setCompanyName(item.name)
                                  setTickerDropdownOpen(false)
                                }}
                              >
                                <TickerLogo symbol={item.symbol} isUsListed size={18} />
                                <strong>{item.symbol}</strong>
                                <span className="muted">{item.name}</span>
                              </button>
                            </li>
                          ))
                        )}
                      </ul>
                    )}
                </div>

                <div className="ratings-field">
                  <label htmlFor="rating-company">COMPANY</label>
                  <input
                    id="rating-company"
                    type="text"
                    value={companyName}
                    maxLength={120}
                    placeholder="NVIDIA Corp."
                    onChange={(e) => setCompanyName(e.target.value)}
                  />
                </div>
              </div>

              {ownExistingForSymbol && (
                <p className="ratings-existing-note">
                  You already have a rating on <strong>{ownExistingForSymbol.symbol}</strong> — publishing
                  will update your existing call.
                </p>
              )}

              <div className="ratings-two-col">
                <div className="ratings-field">
                  <label htmlFor="rating-sector">SECTOR</label>
                  <select
                    id="rating-sector"
                    value={sector}
                    onChange={(e) => setSector(e.target.value)}
                  >
                    {sectorOptions.map((sec) => (
                      <option key={sec} value={sec}>
                        {sec}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="ratings-field">
                  <label htmlFor="rating-horizon">HORIZON</label>
                  <select
                    id="rating-horizon"
                    value={horizon}
                    onChange={(e) => setHorizon(e.target.value)}
                  >
                    {HORIZONS.map((h) => (
                      <option key={h} value={h}>
                        {h}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="ratings-field">
                <span className="ratings-field-label">RECOMMENDATION</span>
                <div className="ratings-rec-toggle" role="group" aria-label="Recommendation">
                  {(['BUY', 'HOLD', 'SELL']).map((rec) => {
                    const meta = REC_META[rec]
                    const active = recommendation === rec
                    return (
                      <button
                        key={rec}
                        type="button"
                        className={`ratings-rec-btn ${meta.className} ${active ? 'active' : ''}`}
                        aria-pressed={active}
                        onClick={() => setRecommendation(rec)}
                      >
                        <span aria-hidden="true">{meta.glyph}</span> {meta.label}
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="ratings-field">
                <div className="ratings-comment-label-row">
                  <label htmlFor="rating-comment">JUSTIFICATION COMMENT</label>
                  <span className={`ratings-char-count ${comment.length >= 250 ? 'near-limit' : ''}`}>
                    {comment.length} / 280
                  </span>
                </div>
                <textarea
                  id="rating-comment"
                  rows={4}
                  maxLength={280}
                  value={comment}
                  placeholder="Share your core thesis, valuation view, or key catalyst..."
                  onChange={(e) => setComment(e.target.value)}
                />
              </div>

              {formError && (
                <p className="error" role="alert">
                  {formError}
                </p>
              )}
              {formSuccess && (
                <p className="ratings-success" role="status">
                  {formSuccess}
                </p>
              )}

              <button type="submit" className="ratings-submit-btn" disabled={submitting}>
                {submitting
                  ? 'Saving…'
                  : editingRating
                    ? 'Save Rating Changes'
                    : 'Publish Rating & Comment'}
              </button>

              <p className="ratings-micro-copy">
                Visible immediately to all Henley Trust Capital analysts
              </p>
            </form>
          </section>
        </aside>
      </div>
    </div>
  )
}
