/** Formatting helpers for money, hashrate and dates. */

import type { Asset } from './types'

/**
 * Format a crypto amount at a sensible precision.
 *
 * Amounts arrive as decimal strings from the API - never parse them to float
 * for display-critical rounding decisions. `Number` is used here only for
 * presentation, after the precision decision is already made by the backend.
 */
export function formatCrypto(amount: string | number, asset?: Pick<Asset, 'symbol' | 'decimals'> | null): string {
  const value = typeof amount === 'string' ? Number.parseFloat(amount) : amount
  if (!Number.isFinite(value)) return '—'

  const decimals = asset?.decimals ?? 8
  // Small balances need more digits to be meaningful; large ones need fewer.
  const shown = value !== 0 && Math.abs(value) < 0.001 ? Math.min(decimals, 8) : Math.min(decimals, 4)

  const formatted = value.toLocaleString('en-GB', {
    minimumFractionDigits: 0,
    maximumFractionDigits: shown,
  })
  return asset?.symbol ? `${formatted} ${asset.symbol}` : formatted
}

export function formatFiat(amount: string | number, currency = 'EUR'): string {
  const value = typeof amount === 'string' ? Number.parseFloat(amount) : amount
  if (!Number.isFinite(value)) return '—'
  return value.toLocaleString('en-GB', {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

/** Hashrate is displayed in the largest unit that keeps the value above 1. */
export function formatHashrate(ths: string | number): string {
  const value = typeof ths === 'string' ? Number.parseFloat(ths) : ths
  if (!Number.isFinite(value)) return '—'
  if (value <= 0) return '0 TH/s'
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)} EH/s`
  if (value >= 1_000) return `${(value / 1_000).toFixed(2)} PH/s`
  if (value >= 1) return `${value.toFixed(2)} TH/s`
  // GPU and CPU contracts are naturally far below 1 TH/s; showing "0.00 TH/s"
  // hides useful information, so step down to GH/s, MH/s and kH/s.
  if (value >= 0.001) return `${(value * 1_000).toFixed(2)} GH/s`
  if (value >= 0.000001) return `${(value * 1_000_000).toFixed(2)} MH/s`
  return `${(value * 1_000_000_000).toFixed(2)} kH/s`
}

export function formatPower(watts: string | number): string {
  const value = typeof watts === 'string' ? Number.parseFloat(watts) : watts
  if (!Number.isFinite(value)) return '—'
  return value >= 1000 ? `${(value / 1000).toFixed(2)} kW` : `${value.toFixed(0)} W`
}

export function formatPercent(value: string | number, digits = 2): string {
  const n = typeof value === 'string' ? Number.parseFloat(value) : value
  if (!Number.isFinite(n)) return '—'
  return `${n.toFixed(digits)}%`
}

/** Basis points to a readable percentage: 1000 -> "10%". */
export function formatBps(bps: number): string {
  const pct = bps / 100
  return `${Number.isInteger(pct) ? pct : pct.toFixed(2)}%`
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return '—'
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return '—'
  const seconds = Math.round((Date.now() - then) / 1000)
  if (seconds < 60) return 'just now'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.round(hours / 24)
  if (days < 30) return `${days}d ago`
  return formatDate(iso)
}

/** Truncate an address for display, keeping both ends (which is what users check). */
export function shortenAddress(address: string, lead = 8, tail = 6): string {
  if (address.length <= lead + tail + 3) return address
  return `${address.slice(0, lead)}…${address.slice(-tail)}`
}

export function shortenTx(hash: string): string {
  return shortenAddress(hash, 10, 8)
}
