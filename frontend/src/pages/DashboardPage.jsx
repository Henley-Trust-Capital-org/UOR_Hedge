import { lazy, Suspense, useState } from 'react'
import { Link } from 'react-router-dom'
import Change from '../components/Change.jsx'
import StatTile from '../components/StatTile.jsx'
import TickerLogo from '../components/TickerLogo.jsx'
import { formatMoney, formatPercent, formatShares } from '../format.js'
import { usePortfolio } from '../hooks/usePortfolio.js'
import { usePortfolioHistory } from '../hooks/usePortfolioHistory.js'

const AssetAllocationChart = lazy(() => import('../components/AssetAllocationChart.jsx'))
const PortfolioEquityChart = lazy(() => import('../components/PortfolioEquityChart.jsx'))

const STARTING_CAPITAL = 10_000

export default function DashboardPage() {
  const [range, setRange] = useState('1M')
  const { portfolio, error, refreshing, updatedAt, refresh } = usePortfolio()
  const historyState = usePortfolioHistory(range)

  function handleRefresh() {
    refresh()
    historyState.reload()
  }

  if (!portfolio) {
    return error ? (
      <p className="error" role="alert">
        Could not load your portfolio: {error}
      </p>
    ) : (
      <p className="muted">Loading your portfolio…</p>
    )
  }

  const { cash_balance, holdings_value, pending_dividends, total_equity, daily_pl, daily_pl_pct, holdings } = portfolio
  const unrealized = holdings.reduce((total, holding) => total + holding.unrealized_profit_loss, 0)
  const costBasis = holdings.reduce((total, holding) => total + holding.quantity * holding.average_buy_price, 0)
  const totalReturn = total_equity - STARTING_CAPITAL
  const totalReturnPct = (totalReturn / STARTING_CAPITAL) * 100
  const cashWeight = total_equity > 0 ? (cash_balance / total_equity) * 100 : 0
  const investedWeight = total_equity > 0 ? (holdings_value / total_equity) * 100 : 0
  const hasDailyPl = daily_pl !== null && daily_pl !== undefined

  return (
    // While refreshing, the previous numbers stay on screen, slightly faded, instead of flashing a spinner
    <div className={refreshing ? 'dashboard refreshing' : 'dashboard'} aria-busy={refreshing}>
      <div className="dashboard-header">
        <h1 className="dashboard-title">Portfolio Dashboard</h1>
        <div className="refresh">
          {updatedAt && <span className="muted">Updated {updatedAt.toLocaleTimeString()}</span>}
          <button type="button" className="secondary-button" onClick={handleRefresh} disabled={refreshing}>
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
      </div>

      {error && (
        <p className="error" role="alert">
          Showing the last prices we received. {error}
        </p>
      )}

      <div className="kpi-grid">
        <StatTile label="Total Portfolio Value">
          {formatMoney(total_equity)}
          <div className="tile-sub muted">Incl. {formatMoney(pending_dividends)} pending div.</div>
        </StatTile>
        <StatTile label="Daily P/L">
          {hasDailyPl ? (
            <Change amount={daily_pl} percent={daily_pl_pct ?? undefined} />
          ) : (
            <span className="muted">—</span>
          )}
          <div className="tile-sub muted">
            {hasDailyPl ? 'vs. previous market close' : 'Pending market close feed'}
          </div>
        </StatTile>
        <StatTile label="Total Return">
          <Change amount={totalReturn} percent={totalReturnPct} />
          <div className="tile-sub muted">vs. {formatMoney(STARTING_CAPITAL)} start</div>
        </StatTile>
        <StatTile label="Available Cash">
          {formatMoney(cash_balance)}
          <div className="tile-sub muted">{formatPercent(cashWeight)} weight</div>
        </StatTile>
        <StatTile label="Invested Capital">
          {formatMoney(holdings_value)}
          <div className="tile-sub muted">{formatPercent(investedWeight)} weight</div>
        </StatTile>
        <StatTile label="Unrealised P/L">
          <Change amount={unrealized} percent={costBasis > 0 ? (unrealized / costBasis) * 100 : undefined} />
          <div className="tile-sub muted">Open equity cost basis</div>
        </StatTile>
      </div>

      <div className="dashboard-grid">
        <Suspense fallback={<section className="card"><p className="muted">Loading chart…</p></section>}>
          <PortfolioEquityChart
            range={range}
            onRangeChange={setRange}
            {...historyState}
          />
        </Suspense>

        <section className="card">
          <h2>Asset Allocation</h2>
          <Suspense fallback={<p className="muted">Loading chart…</p>}>
            <AssetAllocationChart
              cashBalance={cash_balance}
              holdings={holdings}
              pendingDividends={pending_dividends}
              totalEquity={total_equity}
            />
          </Suspense>
        </section>
      </div>

      <section className="card">
        <h2>
          Portfolio Holdings
          {holdings.length > 0 && (
            <span className="muted holdings-count">
              {' '}· {holdings.length} Active {holdings.length === 1 ? 'Position' : 'Positions'}
            </span>
          )}
        </h2>
        {holdings.length === 0 ? (
          <p className="muted">
            You don’t own any stocks yet. <Link to="/trade">Make your first trade</Link> to start building your
            portfolio.
          </p>
        ) : (
          <div className="table-scroll">
            <table className="holdings-table">
              <thead>
                <tr>
                  <th scope="col">Symbol</th>
                  <th scope="col">Shares</th>
                  <th scope="col">Avg cost</th>
                  <th scope="col">Price</th>
                  <th scope="col">Market value</th>
                  <th scope="col">Unrealized P/L</th>
                  <th scope="col">% of portfolio</th>
                </tr>
              </thead>
              <tbody>
                {holdings.map((holding) => {
                  const cost = holding.quantity * holding.average_buy_price
                  return (
                    <tr key={holding.symbol}>
                      <th scope="row">
                        <div className="holding-identity">
                          <TickerLogo symbol={holding.symbol} isUsListed size={28} />
                          <div className="holding-identity-text">
                            <Link to={`/trade?symbol=${holding.symbol}`}>{holding.symbol}</Link>
                            {holding.name && (
                              // title: hovering shows the full name when it's cut short
                              <span className="company-name" title={holding.name}>
                                {holding.name}
                              </span>
                            )}
                          </div>
                        </div>
                      </th>
                      <td>{formatShares(holding.quantity)}</td>
                      <td>{formatMoney(holding.average_buy_price)}</td>
                      <td>{formatMoney(holding.current_price)}</td>
                      <td>{formatMoney(holding.market_value)}</td>
                      <td>
                        <Change
                          amount={holding.unrealized_profit_loss}
                          percent={cost > 0 ? (holding.unrealized_profit_loss / cost) * 100 : undefined}
                        />
                      </td>
                      <td>{formatPercent((holding.market_value / total_equity) * 100)}</td>
                    </tr>
                  )
                })}
              </tbody>
              <tfoot>
                <tr className="holdings-total-row">
                  <th scope="row">Total Invested Equities</th>
                  <td>—</td>
                  <td>—</td>
                  <td>—</td>
                  <td>{formatMoney(holdings_value)}</td>
                  <td>
                    <Change amount={unrealized} percent={costBasis > 0 ? (unrealized / costBasis) * 100 : undefined} />
                  </td>
                  <td>{formatPercent(investedWeight)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
