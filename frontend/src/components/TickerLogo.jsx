import { useState } from 'react'
import { getLogoUrl, redactLogoUrl } from '../utils/logos.js'

/**
 * Compact square company logo powered by Logo.dev with a clean navy monogram fallback.
 * Never displays broken image icons when VITE_LOGO_DEV_KEY is unset or Logo.dev returns 404.
 */
export default function TickerLogo({ symbol, isUsListed = false, size = 28, className = '' }) {
  const [failedUrl, setFailedUrl] = useState(null)
  const cleanSymbol = String(symbol ?? '').trim().toUpperCase()
  const requestSize = Math.max(64, size * 2)
  const logoUrl = getLogoUrl({ symbol: cleanSymbol, isUsListed, size: requestSize })
  const showImage = Boolean(logoUrl) && failedUrl !== logoUrl
  const monogram = cleanSymbol.slice(0, 4) || '?'

  function handleLogoError() {
    if (import.meta.env.DEV && logoUrl) {
      console.warn(`[TickerLogo] Failed to load Logo.dev image for ${cleanSymbol}: ${redactLogoUrl(logoUrl)}`)
    }
    setFailedUrl(logoUrl)
  }

  return (
    <span
      className={`ticker-logo ${showImage ? 'has-image' : 'is-monogram'} ${className}`.trim()}
      style={{ width: size, height: size, fontSize: Math.max(9, Math.round(size * 0.34)) }}
      aria-hidden="true"
    >
      {showImage ? (
        <img
          src={logoUrl}
          alt=""
          width={size}
          height={size}
          loading="lazy"
          onError={handleLogoError}
        />
      ) : (
        monogram
      )}
    </span>
  )
}
