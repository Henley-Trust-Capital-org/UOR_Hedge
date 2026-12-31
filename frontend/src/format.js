// Number formatting used across the app, so every screen shows money the same way

const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
const quoteMoney = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
})
const shares = new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 })
const percent = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export function formatMoney(value) {
  return money.format(value)
}

// Preserves $0.0001 sub-dollar tick precision while keeping standard $0.01 formatting at/above $1.00
export function formatQuotePrice(value) {
  return quoteMoney.format(value)
}

// "+$50.00", "−$12.30" or "$0.00" (a real minus sign, not a hyphen)
export function formatSignedMoney(value) {
  return `${sign(value)}${money.format(Math.abs(value))}`
}

// "+10.00%", "−3.25%" or "0.00%"
export function formatSignedPercent(value) {
  return `${sign(value)}${percent.format(Math.abs(value))}%`
}

export function formatPercent(value) {
  return `${percent.format(value)}%`
}

export function formatShares(value) {
  return shares.format(value)
}

function sign(value) {
  if (value > 0) return '+'
  if (value < 0) return '−'
  return ''
}

const compactMoney = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  notation: 'compact',
  maximumFractionDigits: 1,
})

// "$10.2K", "$1.3M": short labels for chart axes
export function formatMoneyCompact(value) {
  return compactMoney.format(value)
}


const compactNumber = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
})

// "48.2M", "312.4K": compact counts for volume and trade count columns
export function formatCompactNumber(value) {
  return compactNumber.format(value)
}
