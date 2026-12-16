import { useCallback, useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'

import { ApiError, api } from '../../lib/api'
import {
  cpanelApi,
  type CpanelAssetOption,
  type CpanelMiner,
  type CpanelMinerSku,
  type Paginated,
} from '../../lib/cpanel'
import { hardwareImage } from '../../lib/hardware'
import { Alert, Badge, Button } from '../ui'
import { CpanelSection, SkeletonRows, StatusPill } from './primitives'

const HARDWARE_CLASSES = ['asic', 'gpu', 'cpu'] as const
const BILLING_PERIODS = ['day', 'week', 'month', 'year'] as const
const MINER_STATUSES = ['provisioning', 'active', 'paused', 'suspended', 'expired', 'terminated'] as const
const MINER_PAGE_SIZE = 25
const COMMON_SPEC_KEYS = ['manufacturer', 'model', 'cooling', 'noise_db'] as const
const CUSTOMER_EMAIL_LIST_ID = 'miner-customer-email-suggestions'

interface SpecRow {
  key: string
  value: string
  valueType?: 'string' | 'number' | 'boolean' | 'json'
}

const LABEL_CLASS = 'mb-1.5 block text-sm font-medium text-text-secondary'
const NOTE_CLASS = 'text-xs leading-relaxed text-text-muted'

interface MinersAdminProps {
  search?: string
}

interface SkuFormState {
  id: string | null
  name: string
  slug: string
  tier_name: string
  hardware_class: (typeof HARDWARE_CLASSES)[number]
  reference_hardware: string
  description: string
  marketing_summary: string
  image_url: string
  algorithm: string
  reward_asset: string
  rental_asset: string
  base_hashrate_ths: string
  base_power_w: string
  base_efficiency_jth: string
  rental_price: string
  billing_period: string
  min_term_periods: string
  max_term_periods: string
  auto_renew_default: boolean
  reward_mode: string
  fixed_daily_reward: string
  platform_fee_bps: string
  electricity_fee_bps: string
  meter_electricity: boolean
  pool_fee_passthrough: boolean
  total_supply: string
  requires_kyc_tier: string
  restricted_countries: string
  is_featured: boolean
  is_active: boolean
  available_from: string
  available_until: string
  specs: string
  specsRows: SpecRow[]
  specsAdvanced: boolean
  sort_order: string
  reason: string
}

interface MinerFormState {
  user_email: string
  sku: string
  name: string
  status: string
  term_periods: string
  billing_period: string
  auto_renew: boolean
  started_at: string
  expires_at: string
  uptime_pct: string
  notes: string
  allocation_note: string
  is_sandbox: boolean
  reason: string
}

type MinerEditorState =
  | { mode: 'create'; form: MinerFormState }
  | { mode: 'edit'; id: string; form: MinerFormState; original: MinerFormState }

function specRowFromEntry(key: string, value: unknown): SpecRow {
  if (typeof value === 'number') return { key, value: String(value), valueType: 'number' }
  if (typeof value === 'boolean') return { key, value: String(value), valueType: 'boolean' }
  if (typeof value === 'string') return { key, value, valueType: 'string' }
  if (value === null || value === undefined) return { key, value: '', valueType: 'string' }
  return { key, value: JSON.stringify(value), valueType: 'json' }
}

function defaultSpecRows(): SpecRow[] {
  return COMMON_SPEC_KEYS.map((key) => ({
    key,
    value: key === 'cooling' ? 'air' : '',
    valueType: 'string' as const,
  }))
}

function specsToRows(specs: Record<string, unknown> | null | undefined): SpecRow[] {
  const entries = Object.entries(specs ?? {})
  // Only an empty specs object gets the common keys prefilled; a non-empty
  // object round-trips 1:1 into rows so untouched edits do not gain new keys.
  if (entries.length === 0) return defaultSpecRows()
  return entries.map(([key, value]) => specRowFromEntry(key, value))
}

function rowsToSpecs(rows: SpecRow[]): Record<string, unknown> {
  const specs: Record<string, unknown> = {}
  for (const row of rows) {
    const key = row.key.trim()
    if (!key || !row.value.trim()) continue
    if (row.valueType === 'number') {
      const parsed = Number(row.value)
      specs[key] = Number.isFinite(parsed) ? parsed : row.value
    } else if (row.valueType === 'boolean') {
      specs[key] = row.value.trim().toLowerCase() === 'true'
    } else if (row.valueType === 'json') {
      try {
        specs[key] = JSON.parse(row.value) as unknown
      } catch {
        specs[key] = row.value
      }
    } else {
      specs[key] = row.value
    }
  }
  return specs
}

function parseSpecsJson(text: string): Record<string, unknown> {
  if (!text.trim()) return {}
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    throw new Error('Specs must be valid JSON.')
  }
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('Specs must be a JSON object.')
  }
  return parsed as Record<string, unknown>
}

function capacityRemaining(sku: CpanelMinerSku): number | null {
  if (typeof sku.capacity_remaining === 'number') return sku.capacity_remaining
  if (sku.total_supply !== null && sku.total_supply !== undefined && typeof sku.sold_count === 'number') {
    return Math.max(sku.total_supply - sku.sold_count, 0)
  }
  return null
}

function emptySkuForm(): SkuFormState {
  return {
    id: null,
    name: '',
    slug: '',
    tier_name: '',
    hardware_class: 'asic',
    reference_hardware: '',
    description: '',
    marketing_summary: '',
    image_url: '',
    algorithm: '',
    reward_asset: '',
    rental_asset: '',
    base_hashrate_ths: '',
    base_power_w: '',
    base_efficiency_jth: '',
    rental_price: '',
    billing_period: 'month',
    min_term_periods: '1',
    max_term_periods: '12',
    auto_renew_default: false,
    reward_mode: 'pro_rata_actual',
    fixed_daily_reward: '0',
    platform_fee_bps: '1000',
    electricity_fee_bps: '0',
    meter_electricity: true,
    pool_fee_passthrough: true,
    total_supply: '',
    requires_kyc_tier: '1',
    restricted_countries: '',
    is_featured: false,
    is_active: true,
    available_from: '',
    available_until: '',
    specs: '{\n  "manufacturer": "",\n  "model": "",\n  "cooling": "air",\n  "noise_db": ""\n}',
    specsRows: defaultSpecRows(),
    specsAdvanced: false,
    sort_order: '100',
    reason: 'Staff adjustment',
  }
}

function emptyMinerForm(): MinerFormState {
  return {
    user_email: '',
    sku: '',
    name: '',
    status: 'provisioning',
    term_periods: '1',
    billing_period: '',
    auto_renew: false,
    started_at: '',
    expires_at: '',
    uptime_pct: '0',
    notes: '',
    allocation_note: '',
    is_sandbox: false,
    reason: 'Staff adjustment',
  }
}

function skuToForm(sku: CpanelMinerSku): SkuFormState {
  const specsObject = sku.specs ?? {}
  return {
    id: sku.id,
    name: sku.name,
    slug: sku.slug,
    tier_name: sku.tier_name,
    hardware_class: sku.hardware_class,
    reference_hardware: sku.reference_hardware,
    description: sku.description,
    marketing_summary: sku.marketing_summary,
    image_url: sku.image_url,
    algorithm: sku.algorithm,
    reward_asset: sku.reward_asset,
    rental_asset: sku.rental_asset,
    base_hashrate_ths: decimalText(sku.base_hashrate_ths),
    base_power_w: decimalText(sku.base_power_w),
    base_efficiency_jth: decimalText(sku.base_efficiency_jth),
    rental_price: decimalText(sku.rental_price),
    billing_period: sku.billing_period,
    min_term_periods: String(sku.min_term_periods),
    max_term_periods: String(sku.max_term_periods),
    auto_renew_default: sku.auto_renew_default,
    reward_mode: sku.reward_mode,
    fixed_daily_reward: decimalText(sku.fixed_daily_reward) || '0',
    platform_fee_bps: String(sku.platform_fee_bps),
    electricity_fee_bps: String(sku.electricity_fee_bps),
    meter_electricity: sku.meter_electricity,
    pool_fee_passthrough: sku.pool_fee_passthrough,
    total_supply: sku.total_supply === null ? '' : String(sku.total_supply),
    requires_kyc_tier: String(sku.requires_kyc_tier),
    restricted_countries: (sku.restricted_countries ?? []).join(', '),
    is_featured: sku.is_featured,
    is_active: sku.is_active,
    available_from: isoToLocalInput(sku.available_from),
    available_until: isoToLocalInput(sku.available_until),
    specs: JSON.stringify(specsObject, null, 2),
    specsRows: specsToRows(specsObject),
    specsAdvanced: false,
    sort_order: String(sku.sort_order),
    reason: 'Staff adjustment',
  }
}

function minerToForm(miner: CpanelMiner): MinerFormState {
  return {
    user_email: miner.user_email,
    sku: miner.sku_slug,
    name: miner.name,
    status: miner.status,
    term_periods: String(miner.term_periods),
    billing_period: miner.billing_period,
    auto_renew: miner.auto_renew,
    started_at: isoToLocalInput(miner.started_at),
    expires_at: isoToLocalInput(miner.expires_at),
    uptime_pct: decimalText(miner.uptime_pct),
    notes: miner.notes,
    allocation_note: miner.allocation_note,
    is_sandbox: miner.is_sandbox,
    reason: 'Staff adjustment',
  }
}

function decimalText(value: string | null | undefined): string {
  if (value === null || value === undefined) return ''
  const text = String(value)
  if (!text.includes('.')) return text
  return text.replace(/0+$/, '').replace(/\.$/, '')
}

function isoToLocalInput(value: string | null): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

function localInputToIso(value: string): string | null {
  if (!value) return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) throw new Error('Enter a valid date and time.')
  return date.toISOString()
}

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleString() : '—'
}

function errorText(cause: unknown): string {
  if (cause instanceof ApiError) {
    for (const [field, value] of Object.entries(cause.details)) {
      if (Array.isArray(value) && value.length > 0) {
        return `${field.replaceAll('_', ' ')}: ${String(value[0])}`
      }
      if (typeof value === 'string' && value) {
        return `${field.replaceAll('_', ' ')}: ${value}`
      }
    }
    return cause.message
  }
  if (cause instanceof Error) return cause.message
  return 'The request could not be completed.'
}

function requiredNumber(value: string, label: string): number {
  if (!value.trim()) throw new Error(`${label} is required.`)
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) throw new Error(`${label} must be a number.`)
  return parsed
}

function requiredDecimal(value: string, label: string): string {
  if (!value.trim() || !Number.isFinite(Number(value))) {
    throw new Error(`${label} must be a number.`)
  }
  return value.trim()
}

function buildSkuPayload(form: SkuFormState): Record<string, unknown> {
  if (!form.reason.trim()) throw new Error('A reason is required for the audit log.')
  let specs: Record<string, unknown> = {}
  if (form.specsAdvanced) {
    specs = parseSpecsJson(form.specs)
  } else if (form.specsRows) {
    specs = rowsToSpecs(form.specsRows)
  } else {
    specs = parseSpecsJson(form.specs)
  }

  const countries = form.restricted_countries
    .split(',')
    .map((country) => country.trim().toUpperCase())
    .filter(Boolean)

  return {
    name: form.name.trim(),
    slug: form.slug.trim(),
    tier_name: form.tier_name.trim(),
    description: form.description,
    marketing_summary: form.marketing_summary,
    image_url: form.image_url.trim(),
    hardware_class: form.hardware_class,
    reference_hardware: form.reference_hardware.trim(),
    algorithm: form.algorithm.trim(),
    reward_asset: form.reward_asset,
    rental_asset: form.rental_asset,
    base_hashrate_ths: requiredDecimal(form.base_hashrate_ths, 'Hashrate'),
    base_power_w: requiredDecimal(form.base_power_w, 'Power'),
    base_efficiency_jth: form.base_efficiency_jth.trim()
      ? requiredDecimal(form.base_efficiency_jth, 'Efficiency')
      : '0',
    rental_price: requiredDecimal(form.rental_price, 'Rental price'),
    billing_period: form.billing_period,
    min_term_periods: requiredNumber(form.min_term_periods, 'Minimum term'),
    max_term_periods: requiredNumber(form.max_term_periods, 'Maximum term'),
    auto_renew_default: form.auto_renew_default,
    reward_mode: form.reward_mode,
    fixed_daily_reward: requiredDecimal(form.fixed_daily_reward || '0', 'Fixed daily reward'),
    platform_fee_bps: requiredNumber(form.platform_fee_bps, 'Platform fee'),
    electricity_fee_bps: requiredNumber(form.electricity_fee_bps, 'Electricity fee'),
    meter_electricity: form.meter_electricity,
    pool_fee_passthrough: form.pool_fee_passthrough,
    total_supply: form.total_supply.trim()
      ? requiredNumber(form.total_supply, 'Total supply')
      : null,
    requires_kyc_tier: requiredNumber(form.requires_kyc_tier, 'KYC tier'),
    restricted_countries: countries,
    is_featured: form.is_featured,
    is_active: form.is_active,
    available_from: localInputToIso(form.available_from),
    available_until: localInputToIso(form.available_until),
    specs,
    sort_order: requiredNumber(form.sort_order, 'Sort order'),
    reason: form.reason.trim(),
  }
}

function minerFormValues(form: MinerFormState, creating: boolean): Record<string, unknown> {
  const values: Record<string, unknown> = {
    name: form.name,
    status: form.status,
    term_periods: requiredNumber(form.term_periods, 'Term periods'),
    auto_renew: form.auto_renew,
    started_at: localInputToIso(form.started_at),
    expires_at: localInputToIso(form.expires_at),
    notes: form.notes,
    allocation_note: form.allocation_note,
  }
  if (form.billing_period) values.billing_period = form.billing_period

  if (creating) {
    values.user_email = form.user_email.trim()
    values.sku = form.sku
    values.is_sandbox = form.is_sandbox
  } else {
    values.uptime_pct = requiredDecimal(form.uptime_pct || '0', 'Uptime')
  }
  return values
}

function buildMinerPayload(editor: MinerEditorState): Record<string, unknown> {
  const form = editor.form
  if (form.status === 'active' && !form.expires_at) {
    throw new Error('An active miner requires an expiry date.')
  }
  if (!form.reason.trim()) throw new Error('A reason is required for the audit log.')

  const values = minerFormValues(form, editor.mode === 'create')
  if (editor.mode === 'create') {
    return { ...values, reason: form.reason.trim() }
  }

  // PATCH only what changed. A status-only edit then records the precise
  // `miner.status_change` audit action instead of a broad contract update.
  const original = minerFormValues(editor.original, false)
  const changed: Record<string, unknown> = {}
  for (const [field, value] of Object.entries(values)) {
    if (original[field] !== value) changed[field] = value
  }
  if (Object.keys(changed).length === 0) {
    throw new Error('No contract changes to save.')
  }
  return { ...changed, reason: form.reason.trim() }
}

function Field({
  label,
  hint,
  className,
  children,
}: {
  label: string
  hint?: string
  className?: string
  children: ReactNode
}) {
  return (
    <label className={className}>
      <span className={LABEL_CLASS}>{label}</span>
      {children}
      {hint ? <span className="mt-1 block text-xs text-text-muted">{hint}</span> : null}
    </label>
  )
}

function SkuEditor({
  form,
  assets,
  saving,
  onChange,
  onSubmit,
  onCancel,
}: {
  form: SkuFormState
  assets: CpanelAssetOption[]
  saving: boolean
  onChange: (patch: Partial<SkuFormState>) => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
  onCancel: () => void
}) {
  const editing = form.id !== null
  const knownAssets = new Set(assets.map((asset) => asset.slug))
  const [brokenImageUrl, setBrokenImageUrl] = useState<string | null>(null)
  const trimmedImageUrl = form.image_url.trim()
  // hardwareImage only returns the candidate itself when it is https or
  // same-origin; otherwise it falls back to bundled artwork, which we do
  // not want to show as a preview of the entered URL.
  const safeImageUrl =
    trimmedImageUrl && hardwareImage(form.hardware_class, trimmedImageUrl) === trimmedImageUrl
      ? trimmedImageUrl
      : ''
  const showImagePreview = safeImageUrl !== '' && brokenImageUrl !== safeImageUrl
  const specRows = form.specsRows ?? []

  function updateSpecRows(rows: SpecRow[]) {
    onChange({ specsRows: rows, specs: JSON.stringify(rowsToSpecs(rows), null, 2) })
  }

  function updateSpecRow(index: number, patch: Partial<SpecRow>) {
    updateSpecRows(specRows.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  }

  function addSpecRow() {
    updateSpecRows([...specRows, { key: '', value: '', valueType: 'string' }])
  }

  function removeSpecRow(index: number) {
    updateSpecRows(specRows.filter((_, i) => i !== index))
  }

  function setSpecsAdvanced(advanced: boolean) {
    if (advanced) {
      onChange({ specsAdvanced: true, specs: JSON.stringify(rowsToSpecs(specRows), null, 2) })
      return
    }
    try {
      const parsed = parseSpecsJson(form.specs)
      const rows = specsToRows(parsed)
      onChange({ specsAdvanced: false, specsRows: rows, specs: JSON.stringify(rowsToSpecs(rows), null, 2) })
    } catch {
      // Invalid raw JSON cannot be converted to rows; keep the rows as they
      // were and keep the raw text untouched for the next advanced edit.
      onChange({ specsAdvanced: false })
    }
  }

  return (
    <form
      onSubmit={onSubmit}
      className="mb-5 space-y-4 rounded-lg border border-border-subtle bg-surface-2/30 p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold text-text-primary">{editing ? 'Edit SKU' : 'New SKU'}</h3>
          <p className={NOTE_CLASS}>
            Contract definitions only. Saving a SKU does not rewrite the performance figures already copied
            onto existing customer miner rows.
          </p>
        </div>
        <Badge tone={form.is_active ? 'success' : 'neutral'}>{form.is_active ? 'active' : 'inactive'}</Badge>
      </div>

      <div>
        <p className="mb-3 text-xs font-semibold tracking-wide text-text-muted uppercase">Identity</p>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Name">
            <input
              className="input"
              required
              maxLength={128}
              value={form.name}
              onChange={(event) => onChange({ name: event.target.value })}
            />
          </Field>
          <Field label="Slug" hint="Unique, lowercase; used by the customer API.">
            <input
              className="input font-mono"
              required
              maxLength={128}
              pattern="[-a-zA-Z0-9_]+"
              value={form.slug}
              onChange={(event) => onChange({ slug: event.target.value })}
            />
          </Field>
          <Field label="Hardware class">
            <select
              className="input"
              aria-label="Hardware class"
              value={form.hardware_class}
              onChange={(event) =>
                onChange({ hardware_class: event.target.value as SkuFormState['hardware_class'] })
              }
            >
              {HARDWARE_CLASSES.map((hardwareClass) => (
                <option key={hardwareClass} value={hardwareClass}>
                  {hardwareClass.toUpperCase()}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Tier name" hint="Optional label such as Starter or Pro.">
            <input
              className="input"
              maxLength={32}
              value={form.tier_name}
              onChange={(event) => onChange({ tier_name: event.target.value })}
            />
          </Field>
          <Field label="Algorithm" hint="Must match a fleet algorithm.">
            <input
              className="input font-mono"
              required
              maxLength={32}
              value={form.algorithm}
              onChange={(event) => onChange({ algorithm: event.target.value })}
            />
          </Field>
          <Field label="Reference hardware" className="sm:col-span-2 lg:col-span-1">
            <input
              className="input"
              maxLength={190}
              value={form.reference_hardware}
              onChange={(event) => onChange({ reference_hardware: event.target.value })}
              placeholder="Bitmain Antminer S21"
            />
          </Field>
          <Field label="Marketing summary" className="sm:col-span-2">
            <input
              className="input"
              maxLength={255}
              value={form.marketing_summary}
              onChange={(event) => onChange({ marketing_summary: event.target.value })}
            />
          </Field>
          <Field label="Image URL">
            <input
              className="input"
              aria-label="Image URL"
              maxLength={512}
              value={form.image_url}
              onChange={(event) => onChange({ image_url: event.target.value })}
            />
            {showImagePreview ? (
              <div className="mt-3 overflow-hidden rounded-md border border-border-subtle bg-surface-1 p-2">
                <img
                  src={safeImageUrl}
                  alt={form.name.trim() ? `SKU image preview for ${form.name.trim()}` : 'SKU image preview'}
                  className="h-24 w-auto max-w-full rounded-md object-contain"
                  onError={() => setBrokenImageUrl(safeImageUrl)}
                />
              </div>
            ) : null}
          </Field>
          <Field label="Description" className="sm:col-span-2 lg:col-span-3">
            <textarea
              className="input min-h-20"
              value={form.description}
              onChange={(event) => onChange({ description: event.target.value })}
            />
          </Field>
        </div>
      </div>

      <div>
        <p className="mb-3 text-xs font-semibold tracking-wide text-text-muted uppercase">Performance</p>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Base hashrate (TH/s)">
            <input
              className="input"
              type="number"
              step="any"
              min="0"
              required
              value={form.base_hashrate_ths}
              onChange={(event) => onChange({ base_hashrate_ths: event.target.value })}
            />
          </Field>
          <Field label="Base power (W)">
            <input
              className="input"
              type="number"
              step="any"
              min="0"
              required
              value={form.base_power_w}
              onChange={(event) => onChange({ base_power_w: event.target.value })}
            />
          </Field>
          <Field label="Efficiency (J/TH)" hint="Optional. Blank or 0 derives power ÷ hashrate.">
            <input
              className="input"
              type="number"
              step="any"
              min="0"
              value={form.base_efficiency_jth}
              onChange={(event) => onChange({ base_efficiency_jth: event.target.value })}
            />
          </Field>
        </div>
      </div>

      <div>
        <p className="mb-3 text-xs font-semibold tracking-wide text-text-muted uppercase">Commercial</p>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Reward asset" hint="Asset slug, because USDT has multiple chain rows.">
            <select
              className="input"
              aria-label="Reward asset"
              required
              value={form.reward_asset}
              onChange={(event) => onChange({ reward_asset: event.target.value })}
            >
              <option value="">Select reward asset…</option>
              {form.reward_asset && !knownAssets.has(form.reward_asset) ? (
                <option value={form.reward_asset}>{form.reward_asset} (not in enabled catalogue)</option>
              ) : null}
              {assets.map((asset) => (
                <option key={asset.id} value={asset.slug}>
                  {asset.symbol} · {asset.chain} ({asset.slug})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Rental asset">
            <select
              className="input"
              aria-label="Rental asset"
              required
              value={form.rental_asset}
              onChange={(event) => onChange({ rental_asset: event.target.value })}
            >
              <option value="">Select rental asset…</option>
              {form.rental_asset && !knownAssets.has(form.rental_asset) ? (
                <option value={form.rental_asset}>{form.rental_asset} (not in enabled catalogue)</option>
              ) : null}
              {assets.map((asset) => (
                <option key={asset.id} value={asset.slug}>
                  {asset.symbol} · {asset.chain} ({asset.slug})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Rental price" hint="Per billing period, in the rental asset.">
            <input
              className="input"
              type="number"
              step="any"
              min="0"
              required
              value={form.rental_price}
              onChange={(event) => onChange({ rental_price: event.target.value })}
            />
          </Field>
          <Field label="Billing period">
            <select
              className="input"
              aria-label="Billing period"
              value={form.billing_period}
              onChange={(event) => onChange({ billing_period: event.target.value })}
            >
              {BILLING_PERIODS.map((period) => (
                <option key={period} value={period}>
                  {period}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Minimum term (periods)">
            <input
              className="input"
              type="number"
              min="1"
              required
              value={form.min_term_periods}
              onChange={(event) => onChange({ min_term_periods: event.target.value })}
            />
          </Field>
          <Field label="Maximum term (periods)">
            <input
              className="input"
              type="number"
              min="1"
              required
              value={form.max_term_periods}
              onChange={(event) => onChange({ max_term_periods: event.target.value })}
            />
          </Field>
          <Field label="Platform fee (bps)" hint="1000 bps = 10%.">
            <input
              className="input"
              type="number"
              min="0"
              max="10000"
              required
              value={form.platform_fee_bps}
              onChange={(event) => onChange({ platform_fee_bps: event.target.value })}
            />
          </Field>
          <Field label="Total supply" hint="Blank means limited only by fleet capacity.">
            <input
              className="input"
              type="number"
              min="0"
              value={form.total_supply}
              onChange={(event) => onChange({ total_supply: event.target.value })}
            />
          </Field>
          <Field label="Minimum KYC tier">
            <select
              className="input"
              aria-label="Minimum KYC tier"
              value={form.requires_kyc_tier}
              onChange={(event) => onChange({ requires_kyc_tier: event.target.value })}
            >
              {[0, 1, 2, 3].map((tier) => (
                <option key={tier} value={tier}>
                  Tier {tier}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Sort order">
            <input
              className="input"
              type="number"
              min="0"
              required
              value={form.sort_order}
              onChange={(event) => onChange({ sort_order: event.target.value })}
            />
          </Field>
          <div className="flex flex-col justify-end gap-2 pb-1">
            <label className="flex items-center gap-2 text-sm text-text-secondary">
              <input
                type="checkbox"
                className="size-4 accent-accent-500"
                aria-label="Active in catalogue"
                checked={form.is_active}
                onChange={(event) => onChange({ is_active: event.target.checked })}
              />
              Active in catalogue
            </label>
            <label className="flex items-center gap-2 text-sm text-text-secondary">
              <input
                type="checkbox"
                className="size-4 accent-accent-500"
                aria-label="Featured"
                checked={form.is_featured}
                onChange={(event) => onChange({ is_featured: event.target.checked })}
              />
              Featured
            </label>
          </div>
        </div>
        <label className="mt-3 flex items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            className="size-4 accent-accent-500"
            aria-label="Meter actual electricity cost rather than a flat bps deduction"
            checked={form.meter_electricity}
            onChange={(event) => onChange({ meter_electricity: event.target.checked })}
          />
          Meter actual electricity cost rather than a flat bps deduction
        </label>
      </div>

      <details className="rounded-lg border border-border-subtle bg-surface-1/60 p-4">
        <summary className="cursor-pointer text-sm font-semibold text-text-secondary">
          Advanced terms and specs
        </summary>
        <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Reward mode">
            <select
              className="input"
              aria-label="Reward mode"
              value={form.reward_mode}
              onChange={(event) => onChange({ reward_mode: event.target.value })}
            >
              <option value="pro_rata_actual">Pro-rata actual</option>
              <option value="fixed_rate">Fixed rate (liability risk)</option>
            </select>
          </Field>
          <Field label="Fixed daily reward" hint="Only used by fixed-rate SKUs; per TH/s per day.">
            <input
              className="input"
              type="number"
              step="any"
              min="0"
              value={form.fixed_daily_reward}
              onChange={(event) => onChange({ fixed_daily_reward: event.target.value })}
            />
          </Field>
          <Field label="Electricity fee (bps)" hint="Used when metering is off.">
            <input
              className="input"
              type="number"
              min="0"
              max="10000"
              value={form.electricity_fee_bps}
              onChange={(event) => onChange({ electricity_fee_bps: event.target.value })}
            />
          </Field>
          <Field label="Available from">
            <input
              className="input"
              type="datetime-local"
              value={form.available_from}
              onChange={(event) => onChange({ available_from: event.target.value })}
            />
          </Field>
          <Field label="Available until">
            <input
              className="input"
              type="datetime-local"
              value={form.available_until}
              onChange={(event) => onChange({ available_until: event.target.value })}
            />
          </Field>
          <Field label="Restricted countries" hint="Comma-separated ISO alpha-2 codes.">
            <input
              className="input font-mono"
              value={form.restricted_countries}
              onChange={(event) => onChange({ restricted_countries: event.target.value })}
              placeholder="US, KP"
            />
          </Field>
          <div className="flex flex-col justify-end gap-2 pb-1">
            <label className="flex items-center gap-2 text-sm text-text-secondary">
              <input
                type="checkbox"
                className="size-4 accent-accent-500"
                aria-label="Pass pool fee through"
                checked={form.pool_fee_passthrough}
                onChange={(event) => onChange({ pool_fee_passthrough: event.target.checked })}
              />
              Pass pool fee through
            </label>
            <label className="flex items-center gap-2 text-sm text-text-secondary">
              <input
                type="checkbox"
                className="size-4 accent-accent-500"
                aria-label="Auto-renew by default"
                checked={form.auto_renew_default}
                onChange={(event) => onChange({ auto_renew_default: event.target.checked })}
              />
              Auto-renew by default
            </label>
          </div>
        </div>
      </details>

      <div>
        <p className="mb-3 text-xs font-semibold tracking-wide text-text-muted uppercase">Specs</p>
        <p className={`${NOTE_CLASS} mb-3`}>
          Cooling, noise, model, dimensions and other product-page details. Rows with an empty key or an
          empty value are left out when the SKU is saved.
        </p>
        <label className="mb-3 flex items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            className="size-4 accent-accent-500"
            aria-label="Advanced: raw JSON"
            checked={form.specsAdvanced}
            onChange={(event) => setSpecsAdvanced(event.target.checked)}
          />
          Advanced: raw JSON
        </label>
        {form.specsAdvanced ? (
          <Field
            label="Specs (JSON)"
            hint="Cooling, noise, model, dimensions and other product-page details."
          >
            <textarea
              className="input min-h-40 font-mono text-xs"
              aria-label="Specs (JSON)"
              value={form.specs}
              onChange={(event) => onChange({ specs: event.target.value })}
              spellCheck={false}
            />
          </Field>
        ) : (
          <div className="space-y-2">
            {specRows.length === 0 ? (
              <p className={NOTE_CLASS}>No specs yet. Add a spec row to record product-page details.</p>
            ) : null}
            {specRows.map((row, index) => (
              <div key={index} className="flex flex-wrap items-end gap-3" role="group" aria-label={`Spec row ${index + 1}`}>
                <label className="min-w-40 flex-1">
                  <span className={LABEL_CLASS}>Spec key</span>
                  <input
                    className="input font-mono"
                    aria-label={row.key.trim() ? `Spec key ${row.key.trim()}` : `Spec key ${index + 1}`}
                    placeholder="Key"
                    value={row.key}
                    onChange={(event) => updateSpecRow(index, { key: event.target.value })}
                  />
                </label>
                <label className="min-w-40 flex-[2]">
                  <span className={LABEL_CLASS}>Spec value</span>
                  <input
                    className="input"
                    aria-label={
                      row.key.trim() ? `Spec value for ${row.key.trim()}` : `Spec value ${index + 1}`
                    }
                    placeholder="Value"
                    value={row.value}
                    onChange={(event) => updateSpecRow(index, { value: event.target.value })}
                  />
                </label>
                <Button
                  type="button"
                  variant="secondary"
                  className="!px-2 !py-1 !text-xs"
                  aria-label={`Remove spec row ${row.key.trim() || index + 1}`}
                  onClick={() => removeSpecRow(index)}
                  disabled={saving}
                >
                  Remove
                </Button>
              </div>
            ))}
            <Button
              type="button"
              variant="secondary"
              className="!px-2 !py-1 !text-xs"
              aria-label="Add spec row"
              onClick={addSpecRow}
              disabled={saving}
            >
              Add spec
            </Button>
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-end gap-3 border-t border-border-subtle pt-4">
        <Field label="Reason (recorded in the audit log)" className="min-w-64 flex-1">
          <input
            className="input"
            required
            maxLength={255}
            value={form.reason}
            onChange={(event) => onChange({ reason: event.target.value })}
            placeholder="Why is this catalogue changing?"
          />
        </Field>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" loading={saving} disabled={saving}>
            {editing ? 'Save SKU' : 'Create SKU'}
          </Button>
          <Button type="button" variant="secondary" onClick={onCancel} disabled={saving}>
            Cancel
          </Button>
        </div>
      </div>
    </form>
  )
}

function MinerEditorCard({
  editor,
  skus,
  saving,
  onChange,
  onSubmit,
  onCancel,
}: {
  editor: MinerEditorState
  skus: CpanelMinerSku[]
  saving: boolean
  onChange: (patch: Partial<MinerFormState>) => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
  onCancel: () => void
}) {
  const creating = editor.mode === 'create'
  const form = editor.form
  const [emailSuggestions, setEmailSuggestions] = useState<string[]>([])
  const selectedSku = skus.find((sku) => sku.slug === form.sku)
  const selectedSkuRemaining = selectedSku ? capacityRemaining(selectedSku) : null
  const selectedSkuHint = selectedSku
    ? `${selectedSku.sold_count} / ${selectedSku.total_supply ?? '∞'} sold · ${selectedSku.rental_price} ${
        selectedSku.rental_asset
      } per ${selectedSku.billing_period}${
        selectedSkuRemaining === null
          ? ''
          : selectedSkuRemaining === 0
            ? ' · sold out · Capacity remaining: 0 left'
            : ` · Capacity remaining: ${selectedSkuRemaining} left`
      }`
    : undefined

  useEffect(() => {
    if (!creating) return undefined
    let cancelled = false
    const query = form.user_email.trim()
    const handle = window.setTimeout(() => {
      if (query.length < 3) {
        if (!cancelled) setEmailSuggestions([])
        return
      }
      void (async () => {
        try {
          const page = await cpanelApi.users(query)
          if (cancelled) return
          const userRows = Array.isArray(page) ? page : (page.results ?? [])
          const emails = userRows.map((user) => user.email).filter(Boolean)
          setEmailSuggestions(emails.slice(0, 8))
        } catch {
          // Suggestions are a convenience only: ignore lookup failures
          // (including 403 for non-superusers) and keep the free-form input.
          if (!cancelled) setEmailSuggestions([])
        }
      })()
    }, 300)
    return () => {
      cancelled = true
      window.clearTimeout(handle)
    }
  }, [creating, form.user_email])

  return (
    <form
      onSubmit={onSubmit}
      className="mb-5 space-y-4 rounded-lg border border-border-subtle bg-surface-2/30 p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold text-text-primary">
            {creating ? 'Provision customer miner' : 'Edit customer miner'}
          </h3>
          <p className={NOTE_CLASS}>
            SKU, algorithm, reward asset and effective performance are copied when the contract is provisioned.
            To change SKU or performance, terminate this miner and provision a new one.
          </p>
        </div>
        <StatusPill status={form.status} />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {creating ? (
          <>
            <Field label="Customer email">
              <input
                className="input"
                type="text"
                inputMode="email"
                autoComplete="off"
                aria-label="Customer email"
                list={CUSTOMER_EMAIL_LIST_ID}
                required
                value={form.user_email}
                onChange={(event) => onChange({ user_email: event.target.value })}
              />
              <datalist id={CUSTOMER_EMAIL_LIST_ID}>
                {emailSuggestions.map((email) => (
                  <option key={email} value={email} />
                ))}
              </datalist>
            </Field>
            <Field label="SKU" hint={selectedSkuHint}>
              <select
                className="input"
                aria-label="SKU"
                required
                value={form.sku}
                onChange={(event) => {
                  const selected = skus.find((sku) => sku.slug === event.target.value)
                  onChange({
                    sku: event.target.value,
                    billing_period: form.billing_period || selected?.billing_period || '',
                    auto_renew: selected?.auto_renew_default ?? form.auto_renew,
                  })
                }}
              >
                <option value="">Select catalogue SKU…</option>
                {skus.map((sku) => {
                  const remaining = capacityRemaining(sku)
                  const soldOut = remaining === 0
                  return (
                    <option key={sku.id} value={sku.slug} disabled={soldOut}>
                      {sku.name} · {sku.hardware_class.toUpperCase()} · {sku.base_hashrate_ths} TH/s
                      {soldOut ? ' · sold out' : remaining !== null ? ` · ${remaining} left` : ''}
                      {sku.is_active ? '' : ' (inactive)'}
                    </option>
                  )
                })}
              </select>
            </Field>
          </>
        ) : (
          <Field label="SKU (contract definition)" className="sm:col-span-2">
            <input
              className="input font-mono"
              aria-label="SKU (contract definition)"
              value={form.sku}
              readOnly
              disabled
            />
          </Field>
        )}

        <Field label="Label">
          <input
            className="input"
            maxLength={128}
            value={form.name}
            onChange={(event) => onChange({ name: event.target.value })}
            placeholder="Optional customer-facing label"
          />
        </Field>
        <Field label="Status">
          <select
            className="input"
            aria-label="Status"
            value={form.status}
            onChange={(event) => onChange({ status: event.target.value })}
          >
            {MINER_STATUSES.map((status) => (
              <option key={status} value={status}>
                {status}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Term periods">
          <input
            className="input"
            type="number"
            min="1"
            required
            value={form.term_periods}
            onChange={(event) => onChange({ term_periods: event.target.value })}
          />
        </Field>
        <Field label="Billing period" hint={creating ? 'Blank uses the SKU default.' : undefined}>
          <select
            className="input"
            aria-label="Billing period"
            value={form.billing_period}
            onChange={(event) => onChange({ billing_period: event.target.value })}
          >
            <option value="">SKU default</option>
            {BILLING_PERIODS.map((period) => (
              <option key={period} value={period}>
                {period}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Starts at">
          <input
            className="input"
            type="datetime-local"
            value={form.started_at}
            onChange={(event) => onChange({ started_at: event.target.value })}
          />
        </Field>
        <Field label="Expires at" hint={form.status === 'active' ? 'Required while the miner is active.' : undefined}>
          <input
            className="input"
            type="datetime-local"
            required={form.status === 'active'}
            value={form.expires_at}
            onChange={(event) => onChange({ expires_at: event.target.value })}
          />
        </Field>
        {!creating ? (
          <Field label="Uptime (%)">
            <input
              className="input"
              type="number"
              min="0"
              max="100"
              step="0.001"
              value={form.uptime_pct}
              onChange={(event) => onChange({ uptime_pct: event.target.value })}
            />
          </Field>
        ) : (
          <div className="flex flex-col justify-end gap-2 pb-1">
            <label className="flex items-center gap-2 text-sm text-text-secondary">
              <input
                type="checkbox"
                className="size-4 accent-accent-500"
                aria-label="Sandbox miner"
                checked={form.is_sandbox}
                onChange={(event) => onChange({ is_sandbox: event.target.checked })}
              />
              Sandbox miner
            </label>
            {form.is_sandbox ? (
              <p className="text-xs text-warn-400">Simulated contract. It earns nothing real.</p>
            ) : null}
          </div>
        )}
        <div className="flex flex-col justify-end pb-1">
          <label className="flex items-center gap-2 text-sm text-text-secondary">
            <input
              type="checkbox"
              className="size-4 accent-accent-500"
              aria-label="Auto-renew at expiry"
              checked={form.auto_renew}
              onChange={(event) => onChange({ auto_renew: event.target.checked })}
            />
            Auto-renew at expiry
          </label>
          {!creating && form.is_sandbox ? (
            <p className="mt-1 text-xs text-warn-400">Sandbox miner: simulated, no real earnings.</p>
          ) : null}
        </div>
        <Field label="Allocation note" hint="Optional backing-rig or rack reference." className="sm:col-span-2">
          <input
            className="input"
            maxLength={255}
            value={form.allocation_note}
            onChange={(event) => onChange({ allocation_note: event.target.value })}
          />
        </Field>
        <Field label="Notes" className="sm:col-span-2 lg:col-span-3">
          <textarea
            className="input min-h-20"
            value={form.notes}
            onChange={(event) => onChange({ notes: event.target.value })}
          />
        </Field>
      </div>

      <div className="flex flex-wrap items-end gap-3 border-t border-border-subtle pt-4">
        <Field label="Reason (recorded in the audit log)" className="min-w-64 flex-1">
          <input
            className="input"
            required
            maxLength={255}
            value={form.reason}
            onChange={(event) => onChange({ reason: event.target.value })}
            placeholder="Why is this contract changing?"
          />
        </Field>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" loading={saving} disabled={saving}>
            {creating ? 'Provision miner' : 'Save miner'}
          </Button>
          <Button type="button" variant="secondary" onClick={onCancel} disabled={saving}>
            Cancel
          </Button>
        </div>
      </div>
    </form>
  )
}

export function MinersAdmin({ search = '' }: MinersAdminProps) {
  const [skus, setSkus] = useState<CpanelMinerSku[]>([])
  const [miners, setMiners] = useState<CpanelMiner[]>([])
  const [assets, setAssets] = useState<CpanelAssetOption[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState<'sku' | 'miner' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [skuForm, setSkuForm] = useState<SkuFormState | null>(null)
  const [minerEditor, setMinerEditor] = useState<MinerEditorState | null>(null)
  const [minerQuery, setMinerQuery] = useState(search)
  const [minerSearch, setMinerSearch] = useState(search)
  const [minerHardwareClass, setMinerHardwareClass] = useState('')
  const [minerStatusFilter, setMinerStatusFilter] = useState('')
  const [minerPage, setMinerPage] = useState(1)
  const [minerCount, setMinerCount] = useState(0)
  const [skuClassFilter, setSkuClassFilter] = useState('')
  const minerTotalPages = Math.max(1, Math.ceil(minerCount / MINER_PAGE_SIZE))
  const filteredSkus = skuClassFilter
    ? skus.filter((sku) => sku.hardware_class === skuClassFilter)
    : skus

  const loadData = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [skuRows, minerPageResult, assetRows] = await Promise.all([
        cpanelApi.minerSkus(),
        api.get<Paginated<CpanelMiner>>('/backoffice/cpanel/miners/', {
          query: {
            search: minerSearch,
            hardware_class: minerHardwareClass,
            status: minerStatusFilter,
            page: minerPage,
            page_size: MINER_PAGE_SIZE,
          },
        }),
        cpanelApi.assets(),
      ])
      setSkus(skuRows)
      const results = Array.isArray(minerPageResult)
        ? (minerPageResult as unknown as CpanelMiner[])
        : (minerPageResult.results ?? [])
      setMiners(results)
      setMinerCount(
        !Array.isArray(minerPageResult) && typeof minerPageResult.count === 'number'
          ? minerPageResult.count
          : results.length,
      )
      setAssets(assetRows)
    } catch (cause) {
      setError(errorText(cause))
    } finally {
      setLoading(false)
    }
  }, [minerSearch, minerHardwareClass, minerStatusFilter, minerPage])

  useEffect(() => {
    // Defer the fetch so the effect does not synchronously cascade loading state.
    const handle = window.setTimeout(() => {
      void loadData()
    }, 0)
    return () => window.clearTimeout(handle)
  }, [loadData])

  async function saveSku(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!skuForm) return
    setSaving('sku')
    setError(null)
    setNotice(null)
    try {
      const payload = buildSkuPayload(skuForm)
      if (skuForm.id) {
        await cpanelApi.updateMinerSku(skuForm.id, payload)
        setNotice(`SKU ${skuForm.slug} updated. Existing customer miner rows are unchanged.`)
      } else {
        await cpanelApi.createMinerSku(payload)
        setNotice(`SKU ${skuForm.slug} created.`)
      }
      setSkuForm(null)
      await loadData()
    } catch (cause) {
      setError(errorText(cause))
    } finally {
      setSaving(null)
    }
  }

  async function saveMiner(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!minerEditor) return
    setSaving('miner')
    setError(null)
    setNotice(null)
    try {
      const payload = buildMinerPayload(minerEditor)
      if (minerEditor.mode === 'create') {
        await cpanelApi.provisionMiner(payload)
        setNotice('Customer miner provisioned. SKU figures were copied onto the contract.')
      } else {
        await cpanelApi.updateMiner(minerEditor.id, payload)
        setNotice('Customer miner updated and the change was recorded in the audit log.')
      }
      setMinerEditor(null)
      await loadData()
    } catch (cause) {
      setError(errorText(cause))
    } finally {
      setSaving(null)
    }
  }

  return (
    <div className="mt-6 space-y-4">
      {error ? <Alert tone="danger" title="Miner administration error" onDismiss={() => setError(null)}>{error}</Alert> : null}
      {notice ? <Alert tone="success" title="Saved" onDismiss={() => setNotice(null)}>{notice}</Alert> : null}

      <CpanelSection
        title="Miner catalogue"
        subtitle="ASIC, GPU and CPU virtual-miner SKUs, including inactive and retired rows"
        action={
          <Button onClick={() => { setNotice(null); setSkuForm(emptySkuForm()) }} disabled={saving !== null}>
            New SKU
          </Button>
        }
      >
        <div className="mb-4 rounded-lg border border-border-subtle bg-surface-2/40 p-3 text-sm text-text-secondary">
          <p>
            SKU hashrate, power, efficiency and price are <strong className="text-text-primary">contract definitions</strong>.
            Customers rent a copy of these figures when provisioned.
          </p>
          <p className="mt-1 text-xs text-text-muted">
            Editing a SKU does not retroactively change existing miner rows. Changing a customer miner&apos;s SKU
            requires terminating and re-provisioning it so the change is explicit in the audit trail.
          </p>
        </div>

        {skuForm ? (
          <SkuEditor
            form={skuForm}
            assets={assets}
            saving={saving === 'sku'}
            onChange={(patch) => setSkuForm((current) => (current ? { ...current, ...patch } : current))}
            onSubmit={(event) => void saveSku(event)}
            onCancel={() => setSkuForm(null)}
          />
        ) : null}

        <div className="mb-4 flex flex-wrap items-end gap-3">
          <label className="min-w-48">
            <span className={LABEL_CLASS}>SKU hardware class</span>
            <select
              className="input"
              aria-label="SKU hardware class"
              value={skuClassFilter}
              onChange={(event) => setSkuClassFilter(event.target.value)}
            >
              <option value="">All</option>
              {HARDWARE_CLASSES.map((hardwareClass) => (
                <option key={hardwareClass} value={hardwareClass}>
                  {hardwareClass.toUpperCase()}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="max-h-[36rem] overflow-auto [&_thead]:sticky [&_thead]:top-0 [&_thead]:z-10 [&_thead_th]:bg-surface-1">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border-subtle text-text-muted">
                <th>SKU</th>
                <th>Class</th>
                <th>Performance</th>
                <th>Commercial</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading && skus.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-4">
                    <div aria-label="Loading catalogue…">
                      <SkeletonRows rows={4} />
                    </div>
                  </td>
                </tr>
              ) : filteredSkus.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-10 text-center text-text-secondary">
                    {skus.length === 0 ? (
                      <>
                        <p>No SKUs yet. Create the first one.</p>
                        <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-text-muted">
                          Create the first SKU to start provisioning customer miners.
                        </p>
                      </>
                    ) : (
                      <>
                        <p>No SKUs match this hardware class.</p>
                        <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-text-muted">
                          Try a different hardware class.
                        </p>
                      </>
                    )}
                  </td>
                </tr>
              ) : (
                filteredSkus.map((sku) => (
                  <tr key={sku.id} className="border-b border-border-subtle align-top transition-colors hover:bg-surface-2/40">
                    <td className="py-3">
                      <p className="font-medium text-text-primary">{sku.name}</p>
                      <p className="font-mono text-xs text-text-muted">{sku.slug}</p>
                      {sku.reference_hardware ? <p className="mt-1 text-xs text-text-secondary">{sku.reference_hardware}</p> : null}
                      <p className="mt-1 text-xs text-text-muted">{sku.algorithm}</p>
                    </td>
                    <td className="py-3">
                      <Badge tone="info">{sku.hardware_class.toUpperCase()}</Badge>
                    </td>
                    <td className="py-3 text-xs text-text-secondary">
                      <p>{sku.base_hashrate_ths} TH/s</p>
                      <p>{sku.base_power_w} W</p>
                      <p>{sku.base_efficiency_jth} J/TH</p>
                    </td>
                    <td className="py-3 text-xs text-text-secondary">
                      <p>
                        {sku.rental_price} {sku.rental_asset}
                      </p>
                      <p>
                        {sku.billing_period} · {sku.min_term_periods}–{sku.max_term_periods} periods
                      </p>
                      <p>
                        {sku.sold_count} / {sku.total_supply ?? '∞'} sold
                        {sku.total_supply !== null && sku.total_supply !== undefined
                          ? ` · ${capacityRemaining(sku) ?? Math.max(sku.total_supply - sku.sold_count, 0)} remaining`
                          : ''}
                      </p>
                    </td>
                    <td className="py-3">
                      <div className="flex flex-wrap gap-1">
                        <Badge tone={sku.is_active ? 'success' : 'neutral'}>{sku.is_active ? 'active' : 'inactive'}</Badge>
                        {sku.is_featured ? <Badge tone="warning">featured</Badge> : null}
                      </div>
                    </td>
                    <td className="py-3">
                      <Button
                        variant="secondary"
                        className="!px-2 !py-1 !text-xs"
                        aria-label={`Edit ${sku.name}`}
                        onClick={() => { setNotice(null); setSkuForm(skuToForm(sku)) }}
                        disabled={saving !== null}
                      >
                        Edit
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </CpanelSection>

      <CpanelSection
        title="Customer virtual miners"
        subtitle="Provision contracts and update term, status and operational notes"
        action={
          <Button
            onClick={() => { setNotice(null); setMinerEditor({ mode: 'create', form: emptyMinerForm() }) }}
            disabled={saving !== null || skus.length === 0}
          >
            Provision miner
          </Button>
        }
      >
        <form
          className="mb-4 flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            setMinerSearch(minerQuery.trim())
            setMinerPage(1)
          }}
        >
          <label className="min-w-64 flex-1">
            <span className={LABEL_CLASS}>Search contracts</span>
            <input
              className="input"
              aria-label="Search contracts"
              value={minerQuery}
              onChange={(event) => setMinerQuery(event.target.value)}
              placeholder="Customer email or contract label"
            />
          </label>
          <label className="min-w-40">
            <span className={LABEL_CLASS}>Miner hardware class</span>
            <select
              className="input"
              aria-label="Miner hardware class"
              value={minerHardwareClass}
              onChange={(event) => {
                setMinerHardwareClass(event.target.value)
                setMinerPage(1)
              }}
            >
              <option value="">All</option>
              {HARDWARE_CLASSES.map((hardwareClass) => (
                <option key={hardwareClass} value={hardwareClass}>
                  {hardwareClass.toUpperCase()}
                </option>
              ))}
            </select>
          </label>
          <label className="min-w-40">
            <span className={LABEL_CLASS}>Miner status</span>
            <select
              className="input"
              aria-label="Miner status"
              value={minerStatusFilter}
              onChange={(event) => {
                setMinerStatusFilter(event.target.value)
                setMinerPage(1)
              }}
            >
              <option value="">All</option>
              {MINER_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {status}
                </option>
              ))}
            </select>
          </label>
          <Button type="submit" variant="secondary" disabled={saving !== null}>
            Search
          </Button>
          {minerSearch || minerHardwareClass || minerStatusFilter ? (
            <Button
              type="button"
              variant="secondary"
              disabled={saving !== null}
              onClick={() => {
                setMinerQuery('')
                setMinerSearch('')
                setMinerHardwareClass('')
                setMinerStatusFilter('')
                setMinerPage(1)
              }}
            >
              Clear
            </Button>
          ) : null}
        </form>
        <p className="mb-4 text-xs leading-relaxed text-text-muted">
          Contract figures are copied from the SKU at provisioning time. Effective hashrate and power are not
          editable here; terminate and re-provision to change the underlying SKU or performance.
        </p>

        {minerEditor ? (
          <MinerEditorCard
            editor={minerEditor}
            skus={skus}
            saving={saving === 'miner'}
            onChange={(patch) =>
              setMinerEditor((current) => (current ? { ...current, form: { ...current.form, ...patch } } : current))
            }
            onSubmit={(event) => void saveMiner(event)}
            onCancel={() => setMinerEditor(null)}
          />
        ) : null}

        <div className="max-h-[36rem] overflow-auto [&_thead]:sticky [&_thead]:top-0 [&_thead]:z-10 [&_thead_th]:bg-surface-1">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border-subtle text-text-muted">
                <th>Customer</th>
                <th>Contract</th>
                <th>Hardware</th>
                <th>Status</th>
                <th>Hashrate</th>
                <th>Term</th>
                <th>Uptime</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading && miners.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-4">
                    <div aria-label="Loading miners…">
                      <SkeletonRows rows={4} />
                    </div>
                  </td>
                </tr>
              ) : miners.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-text-secondary">
                    <p>No customer miners match this view.</p>
                    <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-text-muted">
                      Try a different search or clear the filters, or provision a new miner.
                    </p>
                  </td>
                </tr>
              ) : (
                miners.map((miner) => (
                  <tr key={miner.id} className="border-b border-border-subtle align-top transition-colors hover:bg-surface-2/40">
                    <td className="py-3">
                      <p>{miner.user_email}</p>
                      <p className="text-xs text-text-muted">created {formatDate(miner.created_at)}</p>
                    </td>
                    <td className="py-3">
                      <p className="font-medium">{miner.name || miner.sku_name}</p>
                      <p className="font-mono text-xs text-text-muted">{miner.sku_slug}</p>
                      {miner.is_sandbox ? <Badge tone="warning">sandbox · no real earnings</Badge> : null}
                    </td>
                    <td className="py-3">
                      <Badge tone="info">{miner.hardware_class.toUpperCase()}</Badge>
                      {miner.reference_hardware ? <p className="mt-1 text-xs text-text-muted">{miner.reference_hardware}</p> : null}
                    </td>
                    <td className="py-3">
                      <StatusPill status={miner.status} />
                    </td>
                    <td className="py-3 text-xs text-text-secondary">
                      <p>{miner.effective_hashrate_ths} TH/s</p>
                      <p>{miner.effective_power_w} W</p>
                      <p>{miner.effective_efficiency_jth} J/TH</p>
                    </td>
                    <td className="py-3 text-xs text-text-secondary">
                      <p>
                        {miner.term_periods} × {miner.billing_period}
                      </p>
                      <p>expires {formatDate(miner.expires_at)}</p>
                      <p>{miner.auto_renew ? 'auto-renew on' : 'auto-renew off'}</p>
                    </td>
                    <td className="py-3">{miner.uptime_pct}%</td>
                    <td className="py-3">
                      <Button
                        variant="secondary"
                        className="!px-2 !py-1 !text-xs"
                        aria-label={`Edit ${miner.name || miner.sku_name || miner.sku_slug}`}
                        onClick={() => {
                          setNotice(null)
                          const form = minerToForm(miner)
                          setMinerEditor({ mode: 'edit', id: miner.id, form, original: form })
                        }}
                        disabled={saving !== null}
                      >
                        Edit
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-text-muted" aria-live="polite">
            Page {minerPage} of {minerTotalPages} · {minerCount} total
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="secondary"
              aria-label="Previous page"
              disabled={minerPage <= 1 || loading || saving !== null}
              onClick={() => setMinerPage((page) => Math.max(1, page - 1))}
            >
              Prev
            </Button>
            <Button
              type="button"
              variant="secondary"
              aria-label="Next page"
              disabled={minerPage >= minerTotalPages || loading || saving !== null}
              onClick={() => setMinerPage((page) => page + 1)}
            >
              Next
            </Button>
          </div>
        </div>
      </CpanelSection>
    </div>
  )
}
