import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../api.js'

// Loads GET /market/screener for view ("actives" | "gainers" | "losers") and optional actives metric ("volume" | "trades")
export function useMarketScreener({ view = 'actives', by = 'volume', top = 25 }) {
  const queryKey = `${view}:${view === 'actives' ? by : ''}:${top}`
  const [state, setState] = useState({ key: null, data: null, error: '', status: 0, updatedAt: null })
  const [reloadCount, setReloadCount] = useState(0)

  useEffect(() => {
    let cancelled = false
    const params = new URLSearchParams({ view, top: String(top) })
    if (view === 'actives') {
      params.set('by', by)
    }

    apiFetch(`/market/screener?${params.toString()}`)
      .then((data) => {
        if (!cancelled) {
          setState({ key: queryKey, data, error: '', status: 200, updatedAt: new Date() })
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setState((prev) => ({
            key: queryKey,
            data: prev.data,
            error: err.message,
            status: err.status ?? 0,
            updatedAt: prev.updatedAt,
          }))
        }
      })

    return () => {
      cancelled = true
    }
  }, [view, by, top, queryKey, reloadCount])

  const reload = useCallback(() => setReloadCount((count) => count + 1), [])
  const current = state.key === queryKey

  return {
    screener: state.data,
    error: current ? state.error : '',
    errorStatus: current ? state.status : 0,
    loading: !current,
    updatedAt: state.updatedAt,
    reload,
  }
}
