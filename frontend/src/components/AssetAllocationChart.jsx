import { Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { formatMoney, formatPercent } from '../format.js'

const CASH_COLOR = '#1d5a8a'
const HOLDING_COLORS = ['#2d7d9a', '#4b9bb3', '#78b7c9', '#a3d0dd', '#64748b']
const MAX_HOLDING_SLICES = 5

function AllocationTooltip({ active, payload }) {
  if (!active || !payload?.length) {
    return null
  }
  const slice = payload[0].payload
  return (
    <div className="chart-tooltip">
      <div className="tooltip-row">
        <span className="allocation-dot" style={{ background: slice.fill }} />
        <strong>{slice.name}</strong>
      </div>
      <div className="tooltip-row">
        <span>{formatMoney(slice.value)}</span>
        <span className="muted">({formatPercent(slice.weight)})</span>
      </div>
    </div>
  )
}

function buildSlices(cashBalance, holdings, totalEquity) {
  const weightOf = (value) => (totalEquity > 0 ? (value / totalEquity) * 100 : 0)
  const sorted = [...holdings].sort((a, b) => b.market_value - a.market_value)

  let visibleHoldings = sorted
  let otherValue = 0
  if (sorted.length > MAX_HOLDING_SLICES) {
    visibleHoldings = sorted.slice(0, MAX_HOLDING_SLICES - 1)
    otherValue = sorted.slice(MAX_HOLDING_SLICES - 1).reduce((sum, h) => sum + h.market_value, 0)
  }

  const slices = [
    {
      name: 'Cash Balance',
      value: cashBalance,
      weight: weightOf(cashBalance),
      fill: CASH_COLOR,
    },
    ...visibleHoldings.map((holding, index) => ({
      name: holding.symbol,
      value: holding.market_value,
      weight: weightOf(holding.market_value),
      fill: HOLDING_COLORS[index % HOLDING_COLORS.length],
    })),
  ]

  if (otherValue > 0) {
    slices.push({
      name: 'Other',
      value: otherValue,
      weight: weightOf(otherValue),
      fill: HOLDING_COLORS[HOLDING_COLORS.length - 1],
    })
  }

  return slices
}

export default function AssetAllocationChart({ cashBalance, holdings, pendingDividends, totalEquity }) {
  const slices = buildSlices(cashBalance, holdings, totalEquity)
  const chartSlices = slices.filter((slice) => slice.value > 0)
  const ringData = chartSlices.length > 0 ? chartSlices : [{ name: 'Cash Balance', value: 1, weight: 0, fill: CASH_COLOR }]
  const cashWeight = totalEquity > 0 ? (cashBalance / totalEquity) * 100 : 0

  return (
    <div className="allocation">
      <div className="donut-wrap" aria-hidden="true">
        <ResponsiveContainer width="100%" height={200}>
          <PieChart>
            <Pie
              data={ringData}
              dataKey="value"
              nameKey="name"
              cx="50%"
              cy="50%"
              innerRadius={62}
              outerRadius={86}
              startAngle={90}
              endAngle={-270}
              stroke="var(--surface)"
              strokeWidth={ringData.length > 1 ? 2 : 0}
              isAnimationActive={false}
            />
            {chartSlices.length > 0 && <Tooltip content={<AllocationTooltip />} />}
          </PieChart>
        </ResponsiveContainer>
        <div className="donut-center">
          <span className="donut-percent">{cashWeight.toFixed(1)}%</span>
          <span className="donut-sub muted">Cash</span>
        </div>
      </div>

      <ul className="allocation-list">
        {slices.map((slice) => (
          <li key={slice.name} className="allocation-row">
            <span className="allocation-label">
              <span className="allocation-dot" style={{ background: slice.fill }} aria-hidden="true" />
              <span>{slice.name}</span>
            </span>
            <span className="allocation-amount">{formatMoney(slice.value)}</span>
            <span className="allocation-weight muted">{formatPercent(slice.weight)}</span>
          </li>
        ))}
      </ul>

      <div className="allocation-footer">
        <span className="muted">Pending Dividends</span>
        <span className="allocation-amount">{formatMoney(pendingDividends)}</span>
      </div>
    </div>
  )
}
