import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../api.js'

// Loads GET /portfolio/history?range={range} on mount, range change, or manual reload()
export function usePortfolioHistory(range) {
  const [state, setState] = useState({ range: null, data: null, error: '' })
  const [reloadCount, setReloadCount] = useState(0)

  useEffect(() => {
    let cancelled = false
    apiFetch(`/portfolio/history?range=${encodeURIComponent(range)}`)
      .then((data) => !cancelled && setState({ range, data, error: '' }))
      .catch((err) => !cancelled && setState((prev) => ({
        range,
        data: prev.data,
        error: err.message,
      })))
    return () => {
      cancelled = true
    }
  }, [range, reloadCount])

  const reload = useCallback(() => setReloadCount((count) => count + 1), [])

  const matchesRange = state.range === range
  return {
    history: state.data,
    error: matchesRange ? state.error : '',
    loading: !matchesRange,
    reload,
  }
}
