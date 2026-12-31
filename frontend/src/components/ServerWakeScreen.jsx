function getWakeStage(elapsedSec, isTimedOut) {
  if (isTimedOut) {
    return {
      key: 'timeout',
      message: 'The server is taking longer than expected to respond.',
      showElapsed: false,
    }
  }
  if (elapsedSec < 3) {
    return {
      key: 'init',
      message: 'Initializing terminal...',
      showElapsed: false,
    }
  }
  if (elapsedSec < 10) {
    return {
      key: 'waking',
      message: 'Waking simulation server — usually takes 20–45 seconds after idle.',
      showElapsed: false,
    }
  }
  if (elapsedSec < 25) {
    return {
      key: 'services',
      message: 'Starting API & market data services...',
      showElapsed: true,
    }
  }
  return {
    key: 'finishing',
    message: 'Almost ready — finishing server startup...',
    showElapsed: true,
  }
}

export default function ServerWakeScreen({
  elapsedMs = 0,
  isTimedOut = false,
  isExiting = false,
  showDetails = true,
  onRetry,
}) {
  const elapsedSec = Math.max(0, Math.floor(elapsedMs / 1000))
  const stage = getWakeStage(elapsedSec, isTimedOut)

  const rootClassName = [
    'wake-screen',
    isExiting ? 'is-exiting' : '',
    isTimedOut ? 'is-timeout' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <div className={rootClassName} data-testid="server-wake-screen">
      <div className="wake-grid-backdrop" aria-hidden="true" />
      <div className="wake-glow-backdrop" aria-hidden="true" />

      <div className="wake-center">
        <div className="wake-emblem-wrap" aria-hidden="true">
          <svg
            className="wake-emblem"
            width="64"
            height="64"
            viewBox="0 0 64 64"
            fill="none"
          >
            <rect
              x="6"
              y="6"
              width="52"
              height="52"
              rx="12"
              stroke="#e8f1fa"
              strokeOpacity="0.22"
              strokeWidth="1.25"
            />
            <rect
              x="10.5"
              y="10.5"
              width="43"
              height="43"
              rx="8.5"
              stroke="#93c5fd"
              strokeOpacity="0.12"
              strokeWidth="1"
            />
            <rect
              className="wake-bar wake-bar-1"
              x="19"
              y="31"
              width="5.5"
              height="15"
              rx="1.2"
              fill="#93c5fd"
              fillOpacity="0.7"
            />
            <rect
              className="wake-bar wake-bar-2"
              x="29.25"
              y="24"
              width="5.5"
              height="22"
              rx="1.2"
              fill="#bfd9f5"
              fillOpacity="0.85"
            />
            <rect
              className="wake-bar wake-bar-3"
              x="39.5"
              y="17"
              width="5.5"
              height="29"
              rx="1.2"
              fill="#e8f1fa"
              fillOpacity="0.96"
            />
            <line
              x1="16.5"
              y1="48.5"
              x2="47.5"
              y2="48.5"
              stroke="#e8f1fa"
              strokeOpacity="0.32"
              strokeWidth="1.25"
              strokeLinecap="round"
            />
          </svg>
        </div>

        <div className={showDetails ? 'wake-details is-visible' : 'wake-details'}>
          <div className="wake-wordmark">HENLEY TRUST CAPITAL</div>

          <svg
            className="wake-curve"
            viewBox="0 0 240 36"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M8 30H232"
              stroke="#e8f1fa"
              strokeOpacity="0.14"
              strokeWidth="1"
              strokeDasharray="2 4"
            />
            <path
              className="wake-curve-path"
              d="M8 28C34 27.5 48 22 74 23C100 24 118 15.5 144 17C170 18.5 196 9.5 232 6"
              stroke="#93c5fd"
              strokeWidth="1.5"
              strokeLinecap="round"
              pathLength="100"
            />
          </svg>

          <div className="wake-track" aria-hidden="true">
            <div className="wake-track-shimmer" />
          </div>

          <div className="wake-status-area">
            <div className="wake-status-row" role="status" aria-live="polite">
              <span key={stage.key} className="wake-status-text">
                {stage.message}
              </span>
              {stage.showElapsed && (
                <span className="wake-elapsed" aria-hidden="true">
                  {elapsedSec}s
                </span>
              )}
            </div>

            {isTimedOut && (
              <div className="wake-retry-block">
                <button
                  type="button"
                  className="wake-retry-button"
                  onClick={onRetry}
                >
                  Retry Connection
                </button>
                <p className="wake-retry-note">
                  Check your connection if retries keep failing.
                </p>
              </div>
            )}
          </div>
        </div>
      </div>

      <footer className={showDetails ? 'wake-footer is-visible' : 'wake-footer'}>
        SIMULATED TRADING · STUDENT-LED EDUCATIONAL RESEARCH PLATFORM
      </footer>
    </div>
  )
}
