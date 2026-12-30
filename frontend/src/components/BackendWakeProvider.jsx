import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { API_BASE_URL, BACKEND_AWAKE_EVENT, BACKEND_SLEEP_EVENT } from '../api.js'
import { BackendWakeContext } from '../hooks/useBackendWake.js'
import ServerWakeScreen from './ServerWakeScreen.jsx'

const PER_REQUEST_TIMEOUT_MS = 10_000
const RETRY_DELAYS_MS = [1500, 2500, 4000]
const MAX_WAKE_DURATION_MS = 75_000
const DETAILS_REVEAL_DELAY_MS = 180
const EXIT_FADE_MS = 280
const DEV_RETRY_PREVIEW_MIN_MS = 750

function getDevPreviewMode() {
  if (!import.meta.env.DEV || typeof window === 'undefined') {
    return null
  }
  const value = new URLSearchParams(window.location.search).get('previewBoot')
  if (value === '1' || value === 'true') {
    return 'boot'
  }
  if (value === 'timeout') {
    return 'timeout'
  }
  return null
}

export default function BackendWakeProvider({ children }) {
  const initialPreview = getDevPreviewMode()
  const previewModeRef = useRef(initialPreview)

  const [hasBooted, setHasBooted] = useState(false)
  const [phase, setPhase] = useState(() => (initialPreview === 'timeout' ? 'timeout' : 'waking'))
  const phaseRef = useRef(phase)
  const [elapsedMs, setElapsedMs] = useState(() =>
    initialPreview === 'timeout' ? MAX_WAKE_DURATION_MS : 0,
  )
  const [showDetails, setShowDetails] = useState(() => Boolean(initialPreview))
  const [runId, setRunId] = useState(0)
  const exitTimerRef = useRef(null)

  const updatePhase = useCallback((nextPhase) => {
    phaseRef.current = nextPhase
    setPhase(nextPhase)
  }, [])

  const triggerWakeCheck = useCallback(() => {
    if (phaseRef.current === 'waking' || phaseRef.current === 'timeout') {
      return
    }
    if (import.meta.env.DEV && previewModeRef.current) {
      previewModeRef.current = 'retry-live'
    }
    clearTimeout(exitTimerRef.current)
    setElapsedMs(0)
    setShowDetails(false)
    updatePhase('waking')
    setRunId((id) => id + 1)
  }, [updatePhase])

  const handleRetry = useCallback(() => {
    if (import.meta.env.DEV && previewModeRef.current) {
      previewModeRef.current = 'retry-live'
    }
    clearTimeout(exitTimerRef.current)
    setElapsedMs(0)
    setShowDetails(true)
    updatePhase('waking')
    setRunId((id) => id + 1)
  }, [updatePhase])

  useEffect(() => {
    const handleBackendSleep = () => {
      triggerWakeCheck()
    }
    window.addEventListener(BACKEND_SLEEP_EVENT, handleBackendSleep)
    return () => window.removeEventListener(BACKEND_SLEEP_EVENT, handleBackendSleep)
  }, [triggerWakeCheck])

  useEffect(() => {
    const currentPreview = import.meta.env.DEV ? previewModeRef.current : null

    // Dev-only immediate timeout snapshot (?previewBoot=timeout before clicking Retry)
    if (import.meta.env.DEV && currentPreview === 'timeout') {
      return undefined
    }

    let cancelled = false
    let activeController = null
    let retryTimer = null
    const startedAt = performance.now()

    const detailsTimer = setTimeout(() => {
      if (!cancelled) {
        setShowDetails(true)
      }
    }, DETAILS_REVEAL_DELAY_MS)

    const elapsedInterval = setInterval(() => {
      if (cancelled) return
      const nowElapsed = performance.now() - startedAt
      if (nowElapsed >= MAX_WAKE_DURATION_MS) {
        clearInterval(elapsedInterval)
        activeController?.abort()
        setElapsedMs(MAX_WAKE_DURATION_MS)
        setShowDetails(true)
        updatePhase('timeout')
        return
      }
      setElapsedMs(nowElapsed)
    }, 250)

    // Dev-only full boot timeline preview (?previewBoot=1)
    if (import.meta.env.DEV && currentPreview === 'boot') {
      setShowDetails(true)
      return () => {
        cancelled = true
        clearTimeout(detailsTimer)
        clearInterval(elapsedInterval)
      }
    }

    async function pollHealth() {
      let attempt = 0
      while (!cancelled) {
        const elapsed = performance.now() - startedAt
        const remaining = MAX_WAKE_DURATION_MS - elapsed
        if (remaining <= 0) {
          clearTimeout(detailsTimer)
          clearInterval(elapsedInterval)
          setElapsedMs(MAX_WAKE_DURATION_MS)
          setShowDetails(true)
          updatePhase('timeout')
          return
        }

        const controller = new AbortController()
        activeController = controller
        const requestTimeout = setTimeout(
          () => controller.abort(),
          Math.min(PER_REQUEST_TIMEOUT_MS, remaining),
        )

        let healthy = false
        try {
          const response = await fetch(`${API_BASE_URL}/health`, {
            method: 'GET',
            cache: 'no-store',
            signal: controller.signal,
          })
          healthy = response.ok
        } catch {
          healthy = false
        } finally {
          clearTimeout(requestTimeout)
        }

        if (cancelled) return

        if (healthy) {
          if (import.meta.env.DEV && currentPreview === 'retry-live') {
            const elapsedSoFar = performance.now() - startedAt
            if (elapsedSoFar < DEV_RETRY_PREVIEW_MIN_MS) {
              await new Promise((resolve) => {
                retryTimer = setTimeout(resolve, DEV_RETRY_PREVIEW_MIN_MS - elapsedSoFar)
              })
              if (cancelled) return
            }
          }

          clearTimeout(detailsTimer)
          clearInterval(elapsedInterval)
          setHasBooted(true)
          updatePhase('exiting')
          window.dispatchEvent(new Event(BACKEND_AWAKE_EVENT))
          exitTimerRef.current = setTimeout(() => {
            updatePhase('ready')
          }, EXIT_FADE_MS)
          return
        }

        const afterAttemptElapsed = performance.now() - startedAt
        const remainingAfter = MAX_WAKE_DURATION_MS - afterAttemptElapsed
        if (remainingAfter <= 0) {
          clearTimeout(detailsTimer)
          clearInterval(elapsedInterval)
          setElapsedMs(MAX_WAKE_DURATION_MS)
          setShowDetails(true)
          updatePhase('timeout')
          return
        }

        const backoff = RETRY_DELAYS_MS[Math.min(attempt, RETRY_DELAYS_MS.length - 1)]
        attempt += 1
        await new Promise((resolve) => {
          retryTimer = setTimeout(resolve, Math.min(backoff, remainingAfter))
        })
      }
    }

    pollHealth()

    return () => {
      cancelled = true
      activeController?.abort()
      clearTimeout(detailsTimer)
      clearTimeout(retryTimer)
      clearInterval(elapsedInterval)
    }
  }, [runId, updatePhase])

  useEffect(() => () => clearTimeout(exitTimerRef.current), [])

  const contextValue = useMemo(
    () => ({
      isBackendReady: hasBooted && (phase === 'ready' || phase === 'exiting'),
      triggerWakeCheck,
    }),
    [hasBooted, phase, triggerWakeCheck],
  )

  const showOverlay = phase !== 'ready'

  return (
    <BackendWakeContext.Provider value={contextValue}>
      {hasBooted ? children : null}
      {showOverlay && (
        <ServerWakeScreen
          elapsedMs={elapsedMs}
          isTimedOut={phase === 'timeout'}
          isExiting={phase === 'exiting'}
          showDetails={showDetails}
          onRetry={handleRetry}
        />
      )}
    </BackendWakeContext.Provider>
  )
}
