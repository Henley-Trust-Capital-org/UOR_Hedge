import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../api.js'

// Loads GET /market/bars/{symbol}?range={range} whenever symbol, range, or reload() changes
export function useBars(symbol, range) {
  const [state, setState] = useState({ symbol: null, range: null, data: null, error: '' })
  const [reloadCount, setReloadCount] = useState(0)

  useEffect(() => {
    if (!symbol) {
      return
    }
    let cancelled = false
    apiFetch(`/market/bars/${encodeURIComponent(symbol)}?range=${encodeURIComponent(range)}`)
      .then((data) => !cancelled && setState({ symbol, range, data, error: '' }))
      .catch((err) => !cancelled && setState((prev) => ({
        symbol,
        range,
        data: prev.symbol === symbol ? prev.data : null,
        error: err.message,
      })))
    return () => {
      cancelled = true
    }
  }, [symbol, range, reloadCount])

  const reload = useCallback(() => setReloadCount((count) => count + 1), [])

  const matchesExact = symbol !== null && state.symbol === symbol && state.range === range
  const matchesSymbol = symbol !== null && state.symbol === symbol
  return {
    data: matchesSymbol ? state.data : null,
    error: matchesExact ? state.error : '',
    loading: symbol !== null && !matchesExact,
    reload,
  }
}
