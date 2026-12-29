const TICKER_DOMAIN_OVERRIDES = {
  TYRES: 'nokiantyres.com',
  BNP: 'group.bnpparibas',
  MFI: 'mapleleaffoods.com',
}

/**
 * Build a Logo.dev image URL for a ticker without causing exchange collisions on non-US symbols.
 * Returns null if no publishable key is configured or the ticker is an unmapped non-US symbol.
 */
export function getLogoUrl({ symbol, isUsListed = false, size = 128 }) {
  const token = import.meta.env.VITE_LOGO_DEV_KEY?.trim()
  // Only accept publishable keys (never secret sk_ keys)
  if (!token || token.startsWith('sk_')) {
    return null
  }

  const ticker = String(symbol ?? '').trim().toUpperCase()
  if (!ticker) {
    return null
  }

  const params = new URLSearchParams({
    token,
    format: 'webp',
    size: String(size),
    retina: 'true',
    fallback: '404',
  })

  // 1. Explicit domain override (avoids exchange/ticker ambiguity)
  const overrideDomain = TICKER_DOMAIN_OVERRIDES[ticker]
  if (overrideDomain) {
    return `https://img.logo.dev/${overrideDomain}?${params.toString()}`
  }

  // 2. Bare ticker lookup ONLY for verified US-listed Alpaca symbols
  if (isUsListed) {
    return `https://img.logo.dev/ticker/${encodeURIComponent(ticker)}?${params.toString()}`
  }

  // 3. Unknown non-US symbol -> fall back to local monogram tile
  return null
}

/** Redact the publishable token before logging a failed Logo.dev URL in development. */
export function redactLogoUrl(url) {
  try {
    const parsed = new URL(url)
    if (parsed.searchParams.has('token')) {
      parsed.searchParams.set('token', 'pk_***')
    }
    return parsed.toString()
  } catch {
    return '[invalid-url]'
  }
}
