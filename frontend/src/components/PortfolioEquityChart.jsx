import { AreaSeries, ColorType, createChart, LineSeries, LineStyle } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { formatMoney } from '../format.js'

const RANGES = ['1W', '1M', '3M', 'YTD', 'ALL']
const EMPTY_POINTS = []

function formatPointDate(isoDate) {
  const [year, month, day] = String(isoDate).split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

function readThemeColors() {
  const styles = getComputedStyle(document.documentElement)
  const isDark = window.matchMedia('(prefers-color-scheme: dark)').matches
  return {
    background: styles.getPropertyValue('--surface').trim() || (isDark ? '#171b21' : '#ffffff'),
    text: styles.getPropertyValue('--muted').trim() || (isDark ? '#9aa5b1' : '#5f6b7a'),
    grid: styles.getPropertyValue('--border').trim() || (isDark ? '#2b323b' : '#e6ebf1'),
    portfolioLine: isDark ? '#58a6ff' : '#1b4965',
    areaTop: isDark ? 'rgba(88, 166, 255, 0.22)' : 'rgba(27, 73, 101, 0.16)',
    areaBottom: isDark ? 'rgba(88, 166, 255, 0.01)' : 'rgba(27, 73, 101, 0.01)',
    benchmarkLine: isDark ? '#8b949e' : '#7c8a99',
  }
}

export default function PortfolioEquityChart({ range, onRangeChange, history, error, loading }) {
  const containerRef = useRef(null)
  const [hovered, setHovered] = useState(null)

  const points = history?.points ?? EMPTY_POINTS
  const hoverScope = `${range}:${points.length}:${points[points.length - 1]?.date ?? ''}`

  useEffect(() => {
    const container = containerRef.current
    if (!container || points.length === 0) {
      return undefined
    }

    const theme = readThemeColors()
    const singlePoint = points.length === 1
    const chart = createChart(container, {
      width: container.clientWidth,
      height: 260,
      layout: {
        background: { type: ColorType.Solid, color: theme.background },
        textColor: theme.text,
        attributionLogo: false,
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { color: theme.grid },
      },
      rightPriceScale: {
        borderVisible: false,
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        borderVisible: false,
        timeVisible: false,
        fixLeftEdge: !singlePoint,
        fixRightEdge: !singlePoint,
      },
      localization: {
        priceFormatter: (price) => formatMoney(price),
      },
      crosshair: {
        vertLine: { width: 1, color: theme.text, labelBackgroundColor: theme.portfolioLine },
        horzLine: { width: 1, color: theme.text, labelBackgroundColor: theme.portfolioLine },
      },
    })

    const benchmarkSeries = chart.addSeries(LineSeries, {
      color: theme.benchmarkLine,
      lineWidth: 2,
      lineStyle: LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
      pointMarkersVisible: singlePoint,
    })

    const portfolioSeries = chart.addSeries(AreaSeries, {
      lineColor: theme.portfolioLine,
      topColor: theme.areaTop,
      bottomColor: theme.areaBottom,
      lineWidth: 2,
      priceLineVisible: singlePoint,
      lastValueVisible: singlePoint,
      pointMarkersVisible: singlePoint,
    })

    benchmarkSeries.setData(points.map((pt) => ({ time: pt.date, value: pt.benchmark_value })))
    portfolioSeries.setData(points.map((pt) => ({ time: pt.date, value: pt.portfolio_value })))
    chart.timeScale().fitContent()

    const lookup = new Map(points.map((pt) => [pt.date, pt]))
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.point) {
        setHovered(null)
        return
      }
      const key = typeof param.time === 'object'
        ? `${param.time.year}-${String(param.time.month).padStart(2, '0')}-${String(param.time.day).padStart(2, '0')}`
        : String(param.time)
      const matched = lookup.get(key)
      setHovered(matched ? { scope: hoverScope, point: matched } : null)
    })

    const resizeObserver = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width
      if (width && width > 0) {
        chart.applyOptions({ width: Math.floor(width) })
      }
    })
    resizeObserver.observe(container)

    return () => {
      resizeObserver.disconnect()
      chart.remove()
    }
  }, [points, hoverScope])

  const hoveredPoint = hovered?.scope === hoverScope ? hovered.point : null
  const activePoint = hoveredPoint ?? (points.length > 0 ? points[points.length - 1] : null)
  const benchmarkSymbol = history?.benchmark_symbol ?? 'SPY'

  return (
    <section className={loading ? 'card equity-chart-card stale' : 'card equity-chart-card'} aria-busy={loading}>
      <div className="chart-header">
        <div className="chart-title-row">
          <h2>Portfolio Equity Curve</h2>
          {history && (
            <span className={history.is_stale ? 'chart-badge stale-badge' : 'chart-badge'}>
              {history.is_stale ? 'STALE CACHE' : `VS ${benchmarkSymbol} BENCHMARK`}
            </span>
          )}
        </div>
        <div className="range-bar" role="group" aria-label="Equity curve timeframe">
          {RANGES.map((option) => (
            <button
              key={option}
              type="button"
              className="range-button"
              aria-pressed={range === option}
              onClick={() => onRangeChange(option)}
            >
              {option}
            </button>
          ))}
        </div>
      </div>

      {activePoint && (
        <div className="chart-readout">
          <span>
            <strong>{formatMoney(activePoint.portfolio_value)}</strong>{' '}
            <span className="muted">Portfolio</span>
          </span>
          <span className="muted">
            {benchmarkSymbol}: {formatMoney(activePoint.benchmark_value)}
          </span>
          <span className="muted">{formatPointDate(activePoint.date)}</span>
        </div>
      )}

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {points.length > 0 ? (
        <div ref={containerRef} className="lw-equity-container" />
      ) : loading ? (
        <p className="muted chart-empty">Loading portfolio equity curve…</p>
      ) : null}

      <div className="equity-legend muted" aria-hidden="true">
        <span className="equity-legend-item">
          <span className="key equity-solid-key" /> Portfolio Value
        </span>
        <span className="equity-legend-item">
          <span className="key equity-dashed-key" /> {benchmarkSymbol} Benchmark ($10,000 start)
        </span>
      </div>
    </section>
  )
}
