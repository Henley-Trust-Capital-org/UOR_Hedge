import { AreaSeries, ColorType, createChart, HistogramSeries } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { formatMoney } from '../format.js'

const RANGES = ['1D', '1W', '1M', '1Y', '5Y']
const EMPTY_BARS = []
const compactVolume = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 })

function formatBarTime(time, isIntraday) {
  if (typeof time === 'string') {
    const [year, month, day] = time.split('-').map(Number)
    return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString('en-US', {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
      timeZone: 'UTC',
    })
  }
  const date = new Date(time * 1000)
  if (isIntraday) {
    return date.toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'America/New_York',
    }) + ' ET'
  }
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
}

function readThemeColors() {
  const styles = getComputedStyle(document.documentElement)
  const isDark = window.matchMedia('(prefers-color-scheme: dark)').matches
  return {
    background: styles.getPropertyValue('--surface').trim() || (isDark ? '#171b21' : '#ffffff'),
    text: styles.getPropertyValue('--muted').trim() || (isDark ? '#9aa5b1' : '#5f6b7a'),
    grid: styles.getPropertyValue('--border').trim() || (isDark ? '#2b323b' : '#e6ebf1'),
    line: isDark ? '#58a6ff' : '#1b4965',
    areaTop: isDark ? 'rgba(88, 166, 255, 0.24)' : 'rgba(27, 73, 101, 0.18)',
    areaBottom: isDark ? 'rgba(88, 166, 255, 0.01)' : 'rgba(27, 73, 101, 0.01)',
    volume: isDark ? 'rgba(154, 165, 177, 0.32)' : 'rgba(148, 163, 184, 0.48)',
  }
}

function feedBadgeLabel(data) {
  if (!data) {
    return ''
  }
  if (data.is_stale) {
    return 'STALE CACHE'
  }
  const feed = data.feed.toUpperCase()
  if (data.range === '1D' || data.range === '1W') {
    return data.is_delayed ? `${feed} DELAYED` : `${feed} LIVE`
  }
  return `${feed} DAILY`
}

export default function PriceVolumeChart({ symbol, range, onRangeChange, data, error, loading }) {
  const containerRef = useRef(null)
  const [hovered, setHovered] = useState(null)

  const bars = data?.bars ?? EMPTY_BARS
  const isIntraday = range === '1D' || range === '1W'
  const hoverScope = `${symbol}:${range}:${bars.length}`

  useEffect(() => {
    const container = containerRef.current
    if (!container || bars.length === 0) {
      return undefined
    }

    const theme = readThemeColors()
    const chart = createChart(container, {
      width: container.clientWidth,
      height: 280,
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
      },
      timeScale: {
        borderVisible: false,
        timeVisible: isIntraday,
        secondsVisible: false,
      },
      crosshair: {
        vertLine: { width: 1, color: theme.text, labelBackgroundColor: theme.line },
        horzLine: { width: 1, color: theme.text, labelBackgroundColor: theme.line },
      },
    })

    const priceSeries = chart.addSeries(AreaSeries, {
      lineColor: theme.line,
      topColor: theme.areaTop,
      bottomColor: theme.areaBottom,
      lineWidth: 2,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    })
    priceSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.08, bottom: 0.24 },
    })

    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: '',
      color: theme.volume,
    })
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    })

    priceSeries.setData(bars.map((bar) => ({ time: bar.time, value: bar.close })))
    volumeSeries.setData(bars.map((bar) => ({ time: bar.time, value: bar.volume, color: theme.volume })))
    chart.timeScale().fitContent()

    const barLookup = new Map(bars.map((bar) => [String(bar.time), bar]))
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.point) {
        setHovered(null)
        return
      }
      const key = typeof param.time === 'object'
        ? `${param.time.year}-${String(param.time.month).padStart(2, '0')}-${String(param.time.day).padStart(2, '0')}`
        : String(param.time)
      const matched = barLookup.get(key)
      setHovered(matched ? { scope: hoverScope, bar: matched } : null)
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
  }, [bars, isIntraday, hoverScope])

  const hoveredBar = hovered?.scope === hoverScope ? hovered.bar : null
  const activeBar = hoveredBar ?? (bars.length > 0 ? bars[bars.length - 1] : null)
  const badge = feedBadgeLabel(data)

  return (
    <section className={loading ? 'card price-chart-card stale' : 'card price-chart-card'} aria-busy={loading}>
      <div className="chart-header">
        <div className="chart-title-row">
          <h2>
            {range === '1D' ? 'Intraday Price Action' : 'Price Action'} — {symbol}
          </h2>
          {badge && (
            <span className={data?.is_stale ? 'chart-badge stale-badge' : 'chart-badge'}>
              {badge}
            </span>
          )}
        </div>
        <div className="range-bar" role="group" aria-label="Chart timeframe">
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

      {activeBar && (
        <div className="chart-readout">
          <strong>{formatMoney(activeBar.close)}</strong>
          <span className="muted">Vol {compactVolume.format(activeBar.volume)}</span>
          <span className="muted">{formatBarTime(activeBar.time, isIntraday)}</span>
        </div>
      )}

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {bars.length > 0 ? (
        <div ref={containerRef} className="lw-chart-container" />
      ) : loading ? (
        <p className="muted chart-empty">Loading {range} price history…</p>
      ) : !error ? (
        <p className="muted chart-empty">No trading bars available for {symbol} in the {range} window.</p>
      ) : null}

      {data && (
        <div className="chart-footer muted">
          <span>{data.volume_note}</span>
          {data.is_stale && <span>Showing cached data — live provider temporarily unavailable</span>}
        </div>
      )}
    </section>
  )
}
