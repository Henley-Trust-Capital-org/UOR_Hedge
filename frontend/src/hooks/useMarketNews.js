import { useCallback, useEffect, useState } from 'react'
import { apiFetch } from '../api.js'

// Loads GET /market/news with scope ("all" | "holdings") or an optional single-ticker override
export function useMarketNews({ scope, symbol, limit = 25 }) {
  const queryKey = `${scope}:${symbol ?? ''}:${limit}`
  const [state, setState] = useState({ key: null, data: null, error: '', updatedAt: null })
  const [reloadCount, setReloadCount] = useState(0)

  useEffect(() => {
    let cancelled = false
    const params = new URLSearchParams({ scope, limit: String(limit) })
    if (symbol) {
      params.set('symbol', symbol)
    }

    apiFetch(`/market/news?${params.toString()}`)
      .then((data) => {
        if (!cancelled) {
          setState({ key: queryKey, data, error: '', updatedAt: new Date() })
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setState((prev) => ({
            key: queryKey,
            data: prev.data,
            error: err.message,
            updatedAt: prev.updatedAt,
          }))
        }
      })

    return () => {
      cancelled = true
    }
  }, [scope, symbol, limit, queryKey, reloadCount])

  const reload = useCallback(() => setReloadCount((count) => count + 1), [])
  const current = state.key === queryKey

  return {
    news: state.data,
    error: current ? state.error : '',
    loading: !current,
    updatedAt: state.updatedAt,
    reload,
  }
}
