import { useCallback, useEffect, useRef, useState } from 'react'
import { apiFetch } from '../api.js'

function sortRatingsList(list) {
  return [...list].sort((a, b) => {
    if (b.net_score !== a.net_score) return b.net_score - a.net_score
    if (b.upvotes !== a.upvotes) return b.upvotes - a.upvotes
    const timeDiff = Date.parse(b.created_at) - Date.parse(a.created_at)
    if (timeDiff !== 0) return timeDiff
    return b.id - a.id
  })
}

function sortStocksList(stocks) {
  return [...stocks].sort((a, b) => {
    if (b.rating_count !== a.rating_count) return b.rating_count - a.rating_count
    if (b.total_upvotes !== a.total_upvotes) return b.total_upvotes - a.total_upvotes
    if (b.total_net_score !== a.total_net_score) return b.total_net_score - a.total_net_score
    const timeDiff = Date.parse(b.latest_rating_at) - Date.parse(a.latest_rating_at)
    if (timeDiff !== 0) return timeDiff
    return a.symbol.localeCompare(b.symbol)
  })
}

function applyOptimisticVote(data, ratingId, nextVote) {
  if (!data) return data

  const patchItem = (item) => {
    if (item.id !== ratingId) return item
    const prevVote = item.user_vote ?? 0
    if (prevVote === nextVote) return item

    let upvotes = item.upvotes
    let downvotes = item.downvotes
    if (prevVote === 1) upvotes -= 1
    if (prevVote === -1) downvotes -= 1
    if (nextVote === 1) upvotes += 1
    if (nextVote === -1) downvotes += 1

    return {
      ...item,
      upvotes,
      downvotes,
      net_score: upvotes - downvotes,
      user_vote: nextVote,
    }
  }

  const nextAll = sortRatingsList(data.all_ratings.map(patchItem))
  const nextStocks = sortStocksList(
    data.stocks.map((group) => {
      const updatedRatings = sortRatingsList(group.ratings.map(patchItem))
      return {
        ...group,
        total_upvotes: updatedRatings.reduce((acc, r) => acc + r.upvotes, 0),
        total_net_score: updatedRatings.reduce((acc, r) => acc + r.net_score, 0),
        ratings: updatedRatings,
      }
    }),
  )

  return { ...data, all_ratings: nextAll, stocks: nextStocks }
}

function applyServerVote(data, serverVote) {
  if (!data) return data

  const patchItem = (item) =>
    item.id === serverVote.rating_id
      ? {
          ...item,
          upvotes: serverVote.upvotes,
          downvotes: serverVote.downvotes,
          net_score: serverVote.net_score,
          user_vote: serverVote.user_vote,
        }
      : item

  const nextAll = sortRatingsList(data.all_ratings.map(patchItem))
  const nextStocks = sortStocksList(
    data.stocks.map((group) => {
      const updatedRatings = sortRatingsList(group.ratings.map(patchItem))
      return {
        ...group,
        total_upvotes: updatedRatings.reduce((acc, r) => acc + r.upvotes, 0),
        total_net_score: updatedRatings.reduce((acc, r) => acc + r.net_score, 0),
        ratings: updatedRatings,
      }
    }),
  )

  return { ...data, all_ratings: nextAll, stocks: nextStocks }
}

export function useRatings({ search, recommendation, sector, period }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [voteError, setVoteError] = useState('')
  const dataRef = useRef(null)
  useEffect(() => {
    dataRef.current = data
  }, [data])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    const params = new URLSearchParams()
    if (search.trim()) params.set('search', search.trim())
    if (recommendation && recommendation !== 'ALL') params.set('recommendation', recommendation)
    if (sector && sector !== 'ALL') params.set('sector', sector)
    if (period && period !== 'all') params.set('period', period)
    const qs = params.toString()

    try {
      const result = await apiFetch(`/ratings${qs ? `?${qs}` : ''}`)
      setData(result)
    } catch (err) {
      setError(err.message || 'Could not load stock ratings.')
    } finally {
      setLoading(false)
    }
  }, [search, recommendation, sector, period])

  useEffect(() => {
    const timer = setTimeout(() => {
      load()
    }, search.trim() ? 200 : 0)
    return () => clearTimeout(timer)
  }, [load, search])

  const createOrUpdateRating = useCallback(
    async (payload) => {
      const result = await apiFetch('/ratings', { method: 'POST', body: payload })
      await load()
      return result
    },
    [load],
  )

  const updateRating = useCallback(
    async (ratingId, payload) => {
      const result = await apiFetch(`/ratings/${ratingId}`, { method: 'PATCH', body: payload })
      await load()
      return result
    },
    [load],
  )

  const deleteRating = useCallback(
    async (ratingId) => {
      await apiFetch(`/ratings/${ratingId}`, { method: 'DELETE' })
      await load()
    },
    [load],
  )

  const castVote = useCallback(async (ratingId, clickedValue, currentUserVote) => {
    setVoteError('')
    const nextVote = currentUserVote === clickedValue ? 0 : clickedValue
    const snapshot = dataRef.current
    setData((prev) => applyOptimisticVote(prev, ratingId, nextVote))

    try {
      const serverVote = await apiFetch(`/ratings/${ratingId}/vote`, {
        method: 'POST',
        body: { value: nextVote },
      })
      setData((prev) => applyServerVote(prev, serverVote))
    } catch (err) {
      setData(snapshot)
      setVoteError(err.message || 'Could not record vote.')
    }
  }, [])

  return {
    data,
    loading,
    error,
    voteError,
    reload: load,
    createOrUpdateRating,
    updateRating,
    deleteRating,
    castVote,
  }
}
