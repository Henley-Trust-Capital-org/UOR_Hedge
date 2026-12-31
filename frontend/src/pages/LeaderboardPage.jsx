import { useMemo, useState } from 'react'
import { useAuth } from '../auth/useAuth.js'
import TickerLogo from '../components/TickerLogo.jsx'
import { formatMoney, formatSignedPercent } from '../format.js'
import { useLeaderboard } from '../hooks/useLeaderboard.js'

const TOP_COUNT = 50
const EMPTY_ENTRIES = []

// A return like "▲ +5.20%": sign + arrow + colour, never colour alone
function Return({ percent }) {
  const direction = percent > 0 ? 'up' : percent < 0 ? 'down' : 'flat'
  const arrow = { up: '▲ ', down: '▼ ', flat: '' }[direction]
  return (
    <span className={`change ${direction}`}>
      {arrow && <span aria-hidden="true">{arrow}</span>}
      {formatSignedPercent(percent)}
    </span>
  )
}

function SortSlider({ mode, onChange, disabled }) {
  const isAlpha = mode === 'alpha'
  return (
    <div
      className={`sort-slider ${isAlpha ? 'is-alpha' : 'is-profit'}${disabled ? ' is-disabled' : ''}`}
      role="group"
      aria-label="Sort leaderboard by"
    >
      <span className="sort-slider-thumb" aria-hidden="true" />
      <button
        type="button"
        className="sort-slider-option"
        aria-pressed={!isAlpha}
        disabled={disabled}
        onClick={() => onChange('profit')}
      >
        Profit
      </button>
      <button
        type="button"
        className="sort-slider-option"
        aria-pressed={isAlpha}
        disabled={disabled}
        onClick={() => onChange('alpha')}
      >
        Alpha
      </button>
    </div>
  )
}

function Row({ entry, displayRank, isMe, showAlpha }) {
  const isBenchmark = Boolean(entry.is_benchmark)
  const rowClass = isBenchmark ? 'benchmark-row' : isMe ? 'me' : undefined

  const alphaTitle =
    !isBenchmark && entry.alpha_vs_sp500_pct != null && entry.spy_return_since_join_pct != null
      ? `Return ${formatSignedPercent(entry.return_percent)} vs SPY ${formatSignedPercent(entry.spy_return_since_join_pct)} since ${entry.join_date}`
      : undefined

  return (
    <tr className={rowClass} aria-current={isMe ? 'true' : undefined}>
      <td className="rank">
        {isBenchmark ? <span className="benchmark-badge">BENCH</span> : displayRank}
      </td>
      <th scope="row">
        {isBenchmark ? (
          <div className="benchmark-identity">
            <TickerLogo symbol={entry.benchmark_symbol || 'SPY'} isUsListed size={24} />
            <div className="benchmark-identity-text">
              <span className="benchmark-name">{entry.username}</span>
              <span className="benchmark-sub">SPY price return · $10,000 start</span>
            </div>
          </div>
        ) : (
          <>
            {entry.username}
            {isMe && <span className="you"> (you)</span>}
          </>
        )}
      </th>
      <td>{formatMoney(entry.total_equity)}</td>
      <td>
        <Return percent={entry.return_percent} />
      </td>
      {showAlpha && (
        <td title={alphaTitle}>
          {isBenchmark ? (
            <span className="muted benchmark-baseline">Baseline (0.00%)</span>
          ) : entry.alpha_vs_sp500_pct != null ? (
            <Return percent={entry.alpha_vs_sp500_pct} />
          ) : (
            <span className="muted">—</span>
          )}
        </td>
      )}
    </tr>
  )
}

export default function LeaderboardPage() {
  const { user } = useAuth()
  const { leaderboard, error, refreshing, updatedAt, refresh } = useLeaderboard()
  const [sortMode, setSortMode] = useState('profit')

  const entries = leaderboard?.entries ?? EMPTY_ENTRIES
  const benchmarkSummary = leaderboard?.benchmark_summary ?? null
  const hasBenchmark = Boolean(benchmarkSummary)
  const effectiveSortMode = hasBenchmark ? sortMode : 'profit'

  const sortedRows = useMemo(() => {
    if (effectiveSortMode !== 'alpha') {
      return entries.map((entry) => ({ entry, displayRank: entry.rank }))
    }

    const sorted = [...entries].sort((a, b) => {
      const aAlpha = a.alpha_vs_sp500_pct ?? -Infinity
      const bAlpha = b.alpha_vs_sp500_pct ?? -Infinity
      if (bAlpha !== aAlpha) return bAlpha - aAlpha
      if (b.total_equity !== a.total_equity) return b.total_equity - a.total_equity
      if (a.is_benchmark !== b.is_benchmark) return a.is_benchmark ? 1 : -1
      return a.username.localeCompare(b.username)
    })

    let humanPosition = 0
    let prevAlpha = null
    let prevRank = null
    return sorted.map((entry) => {
      if (entry.is_benchmark) {
        return { entry, displayRank: null }
      }
      humanPosition += 1
      const alpha = entry.alpha_vs_sp500_pct
      const rank = prevAlpha !== null && alpha === prevAlpha ? prevRank : humanPosition
      prevAlpha = alpha
      prevRank = rank
      return { entry, displayRank: rank }
    })
  }, [entries, effectiveSortMode])

  if (!leaderboard) {
    return error ? (
      <p className="error" role="alert">
        Could not load the leaderboard: {error}
      </p>
    ) : (
      <p className="muted">Loading the leaderboard…</p>
    )
  }

  const { my_rank, total_members, is_stale } = leaderboard
  const meRow = sortedRows.find((row) => !row.entry.is_benchmark && row.entry.username === user.username)
  const me = meRow?.entry ?? null
  const topLimit = hasBenchmark ? TOP_COUNT + 1 : TOP_COUNT
  const top = sortedRows.slice(0, topLimit)
  const meOutsideTop = Boolean(meRow && !top.includes(meRow))
  const colSpan = hasBenchmark ? 5 : 4

  return (
    <div className={refreshing ? 'leaderboard refreshing' : 'leaderboard'} aria-busy={refreshing}>
      <div className="dashboard-header">
        <h1>Society leaderboard</h1>
        <div className="refresh">
          {is_stale && <span className="chart-badge stale-badge">Stale data</span>}
          {updatedAt && <span className="muted">Updated {updatedAt.toLocaleTimeString()}</span>}
          <button type="button" className="secondary-button" onClick={refresh} disabled={refreshing}>
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
      </div>

      {error && (
        <p className="error" role="alert">
          Showing the last standings we received. {error}
        </p>
      )}

      <section className="stat-row">
        <div className="stat-tile">
          <div className="stat-label">Your rank</div>
          <div className="stat-value">
            #{my_rank} <span className="muted of-total">of {total_members}</span>
          </div>
        </div>
        {me && (
          <>
            <div className="stat-tile">
              <div className="stat-label">Your total equity</div>
              <div className="stat-value">
                {formatMoney(me.total_equity)}{' '}
                <span className="tile-sub-inline">
                  <Return percent={me.return_percent} />
                </span>
              </div>
            </div>
            {hasBenchmark && me.alpha_vs_sp500_pct != null && (
              <div className="stat-tile">
                <div className="stat-label">Your alpha vs S&amp;P 500</div>
                <div className="stat-value">
                  <Return percent={me.alpha_vs_sp500_pct} />
                </div>
                {me.spy_return_since_join_pct != null && (
                  <div className="muted tile-sub">
                    SPY {formatSignedPercent(me.spy_return_since_join_pct)} since {me.join_date}
                  </div>
                )}
              </div>
            )}
          </>
        )}
        {benchmarkSummary && (
          <div className="stat-tile benchmark-stat-tile">
            <div className="stat-label">S&amp;P 500 (Buy &amp; Hold)</div>
            <div className="stat-value">
              {formatMoney(benchmarkSummary.current_value)}{' '}
              <span className="tile-sub-inline">
                <Return percent={benchmarkSummary.total_return_pct} />
              </span>
            </div>
            <div className="muted tile-sub">
              {benchmarkSummary.analysts_beating_count} of {benchmarkSummary.total_analysts} beating SPY (
              {benchmarkSummary.beating_pct}%)
            </div>
          </div>
        )}
      </section>

      <section className="card">
        <div className="leaderboard-card-header">
          <div>
            <h2>{total_members > TOP_COUNT ? `Top ${TOP_COUNT}` : 'Standings'}</h2>
            <p className="muted">
              {effectiveSortMode === 'alpha'
                ? 'Sorted by excess return vs S&P 500 over each analyst’s active period.'
                : 'Ranked by total equity (cash + live value of holdings). Everyone starts with $10,000.'}
            </p>
          </div>
          {hasBenchmark && (
            <SortSlider
              mode={effectiveSortMode}
              onChange={setSortMode}
              disabled={!hasBenchmark}
            />
          )}
        </div>

        <div className="table-scroll">
          <table className="leaderboard-table">
            <thead>
              <tr>
                <th scope="col">Rank</th>
                <th scope="col">Member</th>
                <th scope="col">Total equity</th>
                <th scope="col">Return</th>
                {hasBenchmark && <th scope="col">vs. S&amp;P 500</th>}
              </tr>
            </thead>
            <tbody>
              {top.map(({ entry, displayRank }) => (
                <Row
                  key={entry.is_benchmark ? '__benchmark_spy__' : entry.username}
                  entry={entry}
                  displayRank={displayRank}
                  isMe={!entry.is_benchmark && entry === me}
                  showAlpha={hasBenchmark}
                />
              ))}
              {meOutsideTop && meRow && (
                <>
                  <tr className="gap" aria-hidden="true">
                    <td colSpan={colSpan}>…</td>
                  </tr>
                  <Row
                    entry={meRow.entry}
                    displayRank={meRow.displayRank}
                    isMe
                    showAlpha={hasBenchmark}
                  />
                </>
              )}
            </tbody>
          </table>
        </div>

        {benchmarkSummary && (
          <p className="muted leaderboard-footnote">
            {benchmarkSummary.methodology_note} Cohort start: {benchmarkSummary.anchor_date}.
          </p>
        )}
      </section>
    </div>
  )
}
