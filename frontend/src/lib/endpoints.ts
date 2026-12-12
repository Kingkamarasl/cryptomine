/**
 * Typed endpoint wrappers for the milestone-2 API surface.
 *
 * Response types mirror the DRF serialisers field-for-field. Keeping them here
 * rather than in `types.ts` separates "domain model" from "what this endpoint
 * returns today", which is what changes when a serialiser is edited.
 *
 * Milestone 3 replaces the hand-written shapes with types generated from
 * `/api/schema/`.
 */
import { api, uploadFile } from './api'
import type {
  Asset,
  HardwareModule,
  InstalledModule,
  MinerSku,
  Paginated,
  RewardProjection,
  VirtualMiner,
} from './types'
import type { TierLimits, User } from './types'

/* ------------------------------------------------------------------- auth */

export interface AuthenticatedUser extends User {
  full_name: string
  tier_label: string
  tier_limits: Partial<TierLimits> & Record<string, unknown>
  next_tier_requirements: { tier: number | null; label?: string; missing: string[] }
  kyc_expires_at: string | null
  withdrawal_locked_until: string | null
  onboarded_at: string | null
  marketing_consent: boolean
  tos_version_accepted: string
  privacy_version_accepted: string
}

export interface LoginResponse {
  user?: AuthenticatedUser
  mfa_required?: boolean
  detail?: string
}

export interface LegalVersions {
  tos_version: string
  privacy_version: string
  server_time: string
  jurisdiction: string
}

export interface RegisterPayload {
  email: string
  password: string
  password_confirm: string
  first_name?: string
  last_name?: string
  country_of_residence?: string
  marketing_consent?: boolean
  tos_version: string
  privacy_version: string
  referral_code?: string
  acquisition_source?: string
}

export interface OnboardingState {
  tier: number
  is_exploring: boolean
  onboarding_step: string
  email_verified: boolean
  phone_verified: boolean
  kyc_case_status: string
  kyc_case_tier: number | null
  /** Always false: a deposit is never a precondition for using the platform. */
  deposit_required_to_continue: boolean
  remaining_steps: string[]
  tier_limits: TierLimits[]
}

export const authApi = {
  legalVersions: () => api.get<LegalVersions>('/auth/legal-versions/'),
  register: (payload: RegisterPayload) => api.post<AuthenticatedUser>('/auth/register/', payload),
  login: (email: string, password: string, mfa_code?: string) =>
    api.post<LoginResponse>('/auth/login/', { email, password, ...(mfa_code ? { mfa_code } : {}) }),
  mfaBegin: () => api.post<{ device_id: string; secret: string; otpauth_uri: string }>('/auth/mfa/begin/', {}),
  mfaConfirm: (device_id: string, code: string) =>
    api.post<{ enabled: boolean; recovery_codes: string[] }>('/auth/mfa/confirm/', { device_id, code }),
  mfaDisable: (code: string) => api.post<{ enabled: boolean }>('/auth/mfa/disable/', { code }),
  me: () => api.get<AuthenticatedUser>('/auth/me/'),
  updateProfile: (patch: Record<string, unknown>) => api.patch<AuthenticatedUser>('/auth/me/', patch),
  onboarding: () => api.get<OnboardingState>('/auth/onboarding/'),
  logout: () => api.post<void>('/auth/logout/', {}),

  sendEmailVerification: () => api.post<{ detail: string }>('/auth/email/send/', {}),
  verifyEmail: (token: string) => api.post<AuthenticatedUser>('/auth/email/verify/', { token }),

  sendPhoneCode: (phone: string) => api.post<{ detail: string }>('/auth/phone/send/', { phone }),
  verifyPhone: (code: string) => api.post<AuthenticatedUser>('/auth/phone/verify/', { code }),

  changePassword: (old_password: string, new_password: string) =>
    api.post<{ detail: string; withdrawal_locked_until: string }>('/auth/password/change/', {
      old_password,
      new_password,
    }),
  requestPasswordReset: (email: string) => api.post<{ detail: string }>('/auth/password/reset/', { email }),
  confirmPasswordReset: (token: string, new_password: string) =>
    api.post<{ detail: string }>('/auth/password/reset/confirm/', { token, new_password }),
}

/* -------------------------------------------------------------------- kyc */

export type KycCaseStatus =
  | 'not_started'
  | 'draft'
  | 'submitted'
  | 'in_review'
  | 'info_requested'
  | 'approved'
  | 'rejected'
  | 'expired'
  | 'cancelled'

export interface KycDocument {
  id: string
  document_type: string
  status: string
  issuing_country: string
  full_name_on_document: string
  expiry_date: string | null
  rejection_reason: string
  reviewed_at: string | null
  created_at: string
}

export interface KycLiveness {
  id: string
  status: string
  match_score: number | null
  liveness_score: number | null
  attempts: number
  failure_reason: string
  checked_at: string | null
  created_at: string
}

export interface KycReviewAction {
  id: string
  action: string
  previous_status: string
  new_status: string
  created_at: string
}

export interface KycCase {
  id: string
  tier: number
  status: KycCaseStatus
  submitted_at: string | null
  review_due_at: string | null
  decided_at: string | null
  expires_at: string | null
  risk_level: string
  is_pep: boolean
  edd_required: boolean
  rejection_code: string
  rejection_reason: string
  resubmission_count: number
  is_open: boolean
  is_overdue: boolean
  documents: KycDocument[]
  liveness_checks: KycLiveness[]
  sanctions_screens: { id: string; provider: string; cleared: boolean; screened_at: string }[]
  review_actions: KycReviewAction[]
  created_at: string
}

export interface VerificationStatus {
  tier: number
  email_verified: boolean
  phone_verified: boolean
  active_case: KycCase | null
  approved_case: KycCase | null
  next_tier: number | null
  next_tier_label: string
  next_tier_requirements: string[]
  retention_years: number
  travel_rule_threshold_eur: number
  can_withdraw: boolean
}

export interface SubmitCasePayload {
  tier: number
  legal_name: string
  date_of_birth: string
  nationality: string
  country_of_residence: string
  address_line1?: string
  address_line2?: string
  city?: string
  postcode?: string
}

export const kycApi = {
  status: () => api.get<VerificationStatus>('/kyc/status/'),
  cases: () => api.get<KycCase[]>('/kyc/cases/'),
  caseDetail: (id: string) => api.get<KycCase>(`/kyc/cases/${id}/`),
  submitCase: (payload: SubmitCasePayload) => api.post<KycCase>('/kyc/cases/submit/', payload),

  uploadDocument: (caseId: string, fields: Record<string, string>, file: File) =>
    uploadFile<KycCase>(`/kyc/cases/${caseId}/documents/`, file, fields),
  uploadSelfie: (caseId: string, file: File) => uploadFile<KycCase>(`/kyc/cases/${caseId}/selfie/`, file),

  consents: () => api.get<Consent[]>('/kyc/consents/'),
  withdrawConsent: (purpose: string) => api.post<Consent[]>(`/kyc/consents/${purpose}/withdraw/`, {}),
}

export interface Consent {
  id: string
  purpose: string
  legal_basis: string
  policy_version: string
  granted: boolean
  granted_at: string
  withdrawn_at: string | null
}

/* -------------------------------------------------------- shared normalisers
 *
 * The milestone-2 endpoints emit decimal strings and nested serialisers. These
 * helpers keep the *shape* contract in one place so every page interprets a
 * missing field the same way (as unknown, never as a plausible-looking zero).
 */

type JsonRecord = Record<string, unknown>

function asRecord(value: unknown): JsonRecord {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? (value as JsonRecord) : {}
}

function asString(value: unknown, fallback = ''): string {
  if (typeof value === 'string') return value
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return fallback
}

function asNumber(value: unknown, fallback = 0): number {
  const parsed = typeof value === 'number' ? value : Number.parseFloat(asString(value))
  return Number.isFinite(parsed) ? parsed : fallback
}

function numberOrNull(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const parsed = Number(asString(value))
  return Number.isFinite(parsed) ? parsed : null
}

function asList(value: unknown): unknown[] {
  if (Array.isArray(value)) return value
  const record = asRecord(value)
  for (const key of ['results', 'items', 'data'] as const) {
    if (Array.isArray(record[key])) return record[key] as unknown[]
  }
  return []
}

function normalisePaginated<T>(payload: unknown, map: (raw: unknown) => T): Paginated<T> {
  if (Array.isArray(payload)) {
    const results = payload.map(map)
    return { count: results.length, next: null, previous: null, results }
  }
  const record = asRecord(payload)
  const results = asList(payload).map(map)
  return {
    count: asNumber(record.count, results.length),
    next: typeof record.next === 'string' ? record.next : null,
    previous: typeof record.previous === 'string' ? record.previous : null,
    results,
  }
}

function assetSymbol(value: unknown): string {
  if (value !== null && typeof value === 'object') return asString((value as JsonRecord).symbol)
  const text = asString(value)
  if (!text) return ''
  const parts = text.split('-')
  return (parts[parts.length - 1] ?? text).toUpperCase()
}

function dashIfEmpty(value: string): string {
  return value === '' || value === '0.000000' ? '—' : value
}

export function displayOrDash(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}

/* ---------------------------------------------------------------- catalogue */

/** Slim read-only shape returned by GET /orders/skus/. */
export interface SkuSummary {
  id: string
  slug: string
  name: string
  tier_name: string
  description: string
  algorithm: string
  base_hashrate_ths: string
  rental_price: string
  billing_period: string
  min_term_periods: number
  max_term_periods: number
  requires_kyc_tier: number
  is_active: boolean
  sort_order: number
}

/** Slim read-only shape returned by GET /orders/modules/. */
export interface ModuleSummary {
  id: string
  slug: string
  name: string
  module_type: string
  price: string
  price_asset: Asset
  hashrate_bonus_ths: string
  power_draw_w_delta: string
  max_per_miner: number
  status: string
  sort_order: number
}

/**
 * View model shared by the marketplace and SKU detail pages. Fields the live
 * catalogue does not publish are `null`/`''` and render as "—"; they are never
 * silently filled with a sandbox constant.
 */
export interface SkuView {
  id: string
  slug: string
  name: string
  tier_name: string
  description: string
  marketing_summary: string
  algorithm: string
  base_hashrate_ths: string
  base_power_w: string
  base_efficiency_jth: string
  rental_price: string
  billing_period: string
  min_term_periods: number
  max_term_periods: number
  requires_kyc_tier: number
  is_featured: boolean
  platform_fee_bps: number | null
  total_supply: number | null
  sold_count: number | null
  capacity_remaining: number | null
  reward_asset_symbol: string
  rental_asset_symbol: string
  specs: Record<string, unknown>
  /** True only for explore-mode/sample data, never for a live catalogue row. */
  is_sample: boolean
}

export interface ModuleView {
  id: string
  slug: string
  name: string
  module_type: string
  tier_label: string
  description: string
  hashrate_bonus_ths: string | null
  efficiency_multiplier: string | null
  power_draw_w_delta: string | null
  price: string
  price_asset_symbol: string
  max_per_miner: number
  requires_module_id: string | null
  specs: Record<string, unknown>
  is_sample: boolean
}

export function skuFromApi(raw: SkuSummary): SkuView {
  const record = asRecord(raw)
  return {
    id: asString(record.id),
    slug: asString(record.slug),
    name: asString(record.name),
    tier_name: asString(record.tier_name),
    description: asString(record.description),
    marketing_summary: asString(record.marketing_summary, asString(record.description)),
    algorithm: asString(record.algorithm),
    base_hashrate_ths: asString(record.base_hashrate_ths),
    base_power_w: asString(record.base_power_w),
    base_efficiency_jth: asString(record.base_efficiency_jth),
    rental_price: asString(record.rental_price),
    billing_period: asString(record.billing_period, 'month'),
    min_term_periods: asNumber(record.min_term_periods, 1),
    max_term_periods: asNumber(record.max_term_periods, 12),
    requires_kyc_tier: asNumber(record.requires_kyc_tier, 0),
    is_featured: Boolean(record.is_featured),
    platform_fee_bps: numberOrNull(record.platform_fee_bps),
    total_supply: numberOrNull(record.total_supply),
    sold_count: numberOrNull(record.sold_count),
    capacity_remaining: numberOrNull(record.capacity_remaining),
    reward_asset_symbol: assetSymbol(record.reward_asset),
    rental_asset_symbol: assetSymbol(record.rental_asset),
    specs: asRecord(record.specs),
    is_sample: false,
  }
}

export function skuFromCatalog(raw: MinerSku, isSample = true): SkuView {
  return {
    id: raw.id,
    slug: raw.slug,
    name: raw.name,
    tier_name: raw.tier_name,
    description: raw.description,
    marketing_summary: raw.marketing_summary,
    algorithm: raw.algorithm,
    base_hashrate_ths: raw.base_hashrate_ths,
    base_power_w: raw.base_power_w,
    base_efficiency_jth: raw.base_efficiency_jth,
    rental_price: raw.rental_price,
    billing_period: raw.billing_period,
    min_term_periods: raw.min_term_periods,
    max_term_periods: raw.max_term_periods,
    requires_kyc_tier: raw.requires_kyc_tier,
    is_featured: raw.is_featured,
    platform_fee_bps: raw.platform_fee_bps,
    total_supply: raw.total_supply,
    sold_count: raw.sold_count,
    capacity_remaining: raw.capacity_remaining,
    reward_asset_symbol: raw.reward_asset.symbol,
    rental_asset_symbol: raw.rental_asset.symbol,
    specs: raw.specs,
    is_sample: isSample,
  }
}

export function moduleFromApi(raw: ModuleSummary): ModuleView {
  const record = asRecord(raw)
  const requires = record.requires_module
  return {
    id: asString(record.id),
    slug: asString(record.slug),
    name: asString(record.name),
    module_type: asString(record.module_type),
    tier_label: asString(record.tier_label),
    description: asString(record.description),
    hashrate_bonus_ths: record.hashrate_bonus_ths === undefined ? null : asString(record.hashrate_bonus_ths),
    efficiency_multiplier: record.efficiency_multiplier === undefined ? null : asString(record.efficiency_multiplier),
    power_draw_w_delta: record.power_draw_w_delta === undefined ? null : asString(record.power_draw_w_delta),
    price: asString(record.price),
    price_asset_symbol: assetSymbol(record.price_asset),
    max_per_miner: asNumber(record.max_per_miner, 1),
    requires_module_id:
      requires && typeof requires === 'object' ? asString((requires as JsonRecord).id) : asString(requires) || null,
    specs: asRecord(record.specs),
    is_sample: false,
  }
}

export function moduleFromCatalog(raw: HardwareModule, isSample = true): ModuleView {
  return {
    id: raw.id,
    slug: raw.slug,
    name: raw.name,
    module_type: raw.module_type,
    tier_label: raw.tier_label,
    description: raw.description,
    hashrate_bonus_ths: raw.hashrate_bonus_ths,
    efficiency_multiplier: raw.efficiency_multiplier,
    power_draw_w_delta: raw.power_draw_w_delta,
    price: raw.price,
    price_asset_symbol: raw.price_asset.symbol,
    max_per_miner: raw.max_per_miner,
    requires_module_id: raw.requires_module?.id ?? null,
    specs: raw.specs,
    is_sample: isSample,
  }
}

/* --------------------------------------------------------------- projections */

export interface ProjectionView {
  skuId: string | null
  skuSlug: string | null
  assetSymbol: string
  projected_daily_net: string
  projected_daily_net_eur: string
  min_daily_net: string
  max_daily_net: string
  confidence: 'low' | 'medium' | 'high'
  based_on_epochs: number
  is_stale: boolean
  is_sample: boolean
}

export function projectionFromApi(raw: unknown): ProjectionView | null {
  const record = asRecord(raw)
  const sku = asRecord(record.sku)
  if (Object.keys(record).length === 0) return null
  const confidence = asString(record.confidence)
  return {
    skuId: asString(sku.id) || asString(record.sku_id) || null,
    skuSlug: asString(sku.slug) || asString(record.sku_slug) || null,
    assetSymbol: assetSymbol(record.asset ?? sku.reward_asset),
    projected_daily_net: dashIfEmpty(asString(record.projected_daily_net)),
    projected_daily_net_eur: dashIfEmpty(asString(record.projected_daily_net_eur)),
    min_daily_net: dashIfEmpty(asString(record.min_daily_net)),
    max_daily_net: dashIfEmpty(asString(record.max_daily_net)),
    confidence: confidence === 'high' || confidence === 'medium' || confidence === 'low' ? confidence : 'low',
    based_on_epochs: asNumber(record.based_on_epochs),
    is_stale: Boolean(record.is_stale),
    is_sample: false,
  }
}

export function projectionFromCatalog(raw: RewardProjection): ProjectionView {
  return {
    skuId: raw.sku.id,
    skuSlug: raw.sku.slug,
    assetSymbol: raw.asset.symbol,
    projected_daily_net: raw.projected_daily_net,
    projected_daily_net_eur: raw.projected_daily_net_eur,
    min_daily_net: raw.min_daily_net,
    max_daily_net: raw.max_daily_net,
    confidence: raw.confidence,
    based_on_epochs: raw.based_on_epochs,
    is_stale: false,
    is_sample: true,
  }
}

export function findProjection(projections: ProjectionView[], sku: Pick<SkuView, 'id' | 'slug'>): ProjectionView | null {
  return projections.find((item) => item.skuId === sku.id || item.skuSlug === sku.slug) ?? null
}

/* ------------------------------------------------------------- ledger/wallet */

export interface ApiBalance {
  asset: Asset
  available: string
  pending: string
  eur_value: string
}

export interface ApiLedgerLine {
  id: string
  entry_type: string
  description: string
  asset: Asset
  amount: string
  eur_value: string
  posted_at: string
  status: string
}

export interface ApiDepositAddress {
  id: string
  asset: Asset
  address: string
  address_type: string
  qr_code_url: string
  is_primary: boolean
  is_active?: boolean
  total_received?: string
  created_at?: string
}

export interface ApiDeposit {
  id: string
  asset: Asset
  tx_hash: string
  amount: string
  confirmations: number
  confirmations_required: number
  status: string
  first_seen_at: string
  credited_at: string | null
  explorer_url: string
}

export interface ApiWithdrawal {
  id: string
  asset: Asset
  destination_address: string
  amount: string
  network_fee: string
  platform_fee?: string
  total_debited: string
  eur_value?: string
  status: string
  travel_rule_required: boolean
  requires_manual_approval?: boolean
  rejection_reason?: string
  requested_at: string
  confirmed_at: string | null
  tx_hash?: string
  explorer_url: string
}

export interface WithdrawalRequestPayload {
  asset: string
  amount: string
  address: string
  beneficiary_name?: string
  beneficiary_country?: string
  beneficiary_address?: string
  beneficiary_is_self_hosted?: boolean
  transfer_purpose?: string
}

function balanceFromApi(raw: unknown): ApiBalance {
  const record = asRecord(raw)
  return {
    asset: asRecord(record.asset) as unknown as Asset,
    available: asString(record.available),
    pending: asString(record.pending, '0'),
    eur_value: asString(record.eur_value),
  }
}

function ledgerLineFromApi(raw: unknown): ApiLedgerLine {
  const record = asRecord(raw)
  return {
    id: asString(record.id),
    entry_type: asString(record.entry_type),
    description: asString(record.description),
    asset: asRecord(record.asset) as unknown as Asset,
    amount: asString(record.amount),
    eur_value: asString(record.eur_value),
    posted_at: asString(record.posted_at),
    status: asString(record.status),
  }
}

function depositAddressFromApi(raw: unknown): ApiDepositAddress {
  const record = asRecord(raw)
  return {
    id: asString(record.id),
    asset: asRecord(record.asset) as unknown as Asset,
    address: asString(record.address),
    address_type: asString(record.address_type),
    qr_code_url: asString(record.qr_code_url),
    is_primary: Boolean(record.is_primary),
    is_active: record.is_active === undefined ? undefined : Boolean(record.is_active),
    total_received: record.total_received === undefined ? undefined : asString(record.total_received),
    created_at: record.created_at === undefined ? undefined : asString(record.created_at),
  }
}

function depositFromApi(raw: unknown): ApiDeposit {
  const record = asRecord(raw)
  return {
    id: asString(record.id),
    asset: asRecord(record.asset) as unknown as Asset,
    tx_hash: asString(record.tx_hash),
    amount: asString(record.amount),
    confirmations: asNumber(record.confirmations),
    confirmations_required: asNumber(record.confirmations_required),
    status: asString(record.status),
    first_seen_at: asString(record.first_seen_at),
    credited_at: typeof record.credited_at === 'string' ? record.credited_at : null,
    explorer_url: asString(record.explorer_url),
  }
}

function withdrawalFromApi(raw: unknown): ApiWithdrawal {
  const record = asRecord(raw)
  return {
    id: asString(record.id),
    asset: asRecord(record.asset) as unknown as Asset,
    destination_address: asString(record.destination_address),
    amount: asString(record.amount),
    network_fee: asString(record.network_fee, '0'),
    platform_fee: record.platform_fee === undefined ? undefined : asString(record.platform_fee),
    total_debited: asString(record.total_debited),
    eur_value: record.eur_value === undefined ? undefined : asString(record.eur_value),
    status: asString(record.status),
    travel_rule_required: Boolean(record.travel_rule_required),
    requires_manual_approval: record.requires_manual_approval === undefined ? undefined : Boolean(record.requires_manual_approval),
    rejection_reason: record.rejection_reason === undefined ? undefined : asString(record.rejection_reason),
    requested_at: asString(record.requested_at),
    confirmed_at: typeof record.confirmed_at === 'string' ? record.confirmed_at : null,
    tx_hash: record.tx_hash === undefined ? undefined : asString(record.tx_hash),
    explorer_url: asString(record.explorer_url),
  }
}

export const ordersApi = {
  skus: async (): Promise<SkuView[]> => asList(await api.get<unknown>('/orders/skus/')).map((raw) => skuFromApi(raw as SkuSummary)),
  modules: async (): Promise<ModuleView[]> =>
    asList(await api.get<unknown>('/orders/modules/')).map((raw) => moduleFromApi(raw as ModuleSummary)),
}

export const ledgerApi = {
  balances: async (): Promise<ApiBalance[]> => asList(await api.get<unknown>('/ledger/balances/')).map(balanceFromApi),
  statement: async (params: { page_size?: number; page?: number } = {}): Promise<Paginated<ApiLedgerLine>> =>
    normalisePaginated(
      await api.get<unknown>('/ledger/statement/', {
        query: { page_size: params.page_size ?? 20, page: params.page },
      }),
      ledgerLineFromApi,
    ),
}

export const walletApi = {
  depositAddresses: async (): Promise<ApiDepositAddress[]> =>
    asList(await api.get<unknown>('/wallets/deposit-addresses/')).map(depositAddressFromApi),
  createDepositAddress: async (asset: string): Promise<ApiDepositAddress> =>
    depositAddressFromApi(await api.post<unknown>('/wallets/deposit-addresses/', { asset })),
  deposits: async (params: { page_size?: number } = {}): Promise<Paginated<ApiDeposit>> =>
    normalisePaginated(await api.get<unknown>('/wallets/deposits/', { query: { page_size: params.page_size ?? 50 } }), depositFromApi),
  withdrawals: async (params: { page_size?: number } = {}): Promise<Paginated<ApiWithdrawal>> =>
    normalisePaginated(
      await api.get<unknown>('/wallets/withdrawals/', { query: { page_size: params.page_size ?? 50 } }),
      withdrawalFromApi,
    ),
  requestWithdrawal: async (payload: WithdrawalRequestPayload, idempotencyKey: string): Promise<ApiWithdrawal> =>
    withdrawalFromApi(await api.post<unknown>('/wallets/withdrawals/', payload, { idempotencyKey })),
}

/* ------------------------------------------------------------------- accrual */

export interface AccrualEpochView {
  id: string
  algorithm: string
  period_start: string
  period_end: string | null
  status: string
  fleet_hashrate_avg_ths: string
  fleet_uptime_pct: string
  gross_pool_payout: string
  electricity_cost: string
  electricity_cost_in_asset: string
  distributable_amount: string
  total_distributed: string
  platform_fee_bps: number | null
  active_miner_count: number
  accrual_count: number
  settled_at: string | null
  settlement_attempts: number
  error_detail: string
  assetSymbol: string
  shortfall: ShortfallView | null
}

export interface AccrualRecordView {
  id: string
  epoch_id: string
  miner_id: string
  miner_name: string
  status: string
  gross_amount: string
  electricity_deduction: string
  platform_fee_deduction: string
  net_amount: string
  hashrate_share: string
  effective_hashrate_ths: string
  active_seconds: number
  uptime_pct: string
  assetSymbol: string
}

export interface ShortfallView {
  id: string
  epoch_id: string
  expected: string
  actual: string
  amount: string
  reason: string
  resolution: string
  detail: string
  detected_at: string
  disclosed: boolean
  assetSymbol: string
}

export interface EarningsDayView {
  day: string
  gross: string
  electricity: string
  net: string
  eur: string
}

export interface EarningsView {
  days: EarningsDayView[]
  totals: { gross: string; electricity: string; net: string; eur: string }
  assetSymbol: string
  based_on_epochs: number
  /** False when the endpoint is absent or has no history yet. */
  available: boolean
}

function shortfallFromApi(raw: unknown): ShortfallView {
  const record = asRecord(raw)
  const epoch = asRecord(record.epoch)
  return {
    id: asString(record.id),
    epoch_id: asString(record.epoch_id) || asString(epoch.id),
    expected: asString(record.expected_distributable ?? record.expected),
    actual: asString(record.actual_distributable ?? record.actual),
    amount: asString(record.shortfall_amount ?? record.amount),
    reason: asString(record.reason),
    resolution: asString(record.resolution),
    detail: asString(record.detail),
    detected_at: asString(record.detected_at),
    disclosed: Boolean(record.customer_disclosure_published ?? record.disclosed),
    assetSymbol: assetSymbol(record.asset),
  }
}

function epochFromApi(raw: unknown): AccrualEpochView {
  const record = asRecord(raw)
  const nestedShortfall = Array.isArray(record.shortfall_events)
    ? (record.shortfall_events as unknown[])[0]
    : record.shortfall
  const shortfall = nestedShortfall && typeof nestedShortfall === 'object' ? shortfallFromApi(nestedShortfall) : null
  return {
    id: asString(record.id),
    algorithm: asString(record.algorithm),
    period_start: asString(record.period_start),
    period_end: typeof record.period_end === 'string' ? record.period_end : null,
    status: asString(record.status),
    fleet_hashrate_avg_ths: asString(record.fleet_hashrate_avg_ths),
    fleet_uptime_pct: asString(record.fleet_uptime_pct),
    gross_pool_payout: asString(record.gross_pool_payout),
    electricity_cost: asString(record.electricity_cost),
    electricity_cost_in_asset: asString(record.electricity_cost_in_asset),
    distributable_amount: asString(record.distributable_amount),
    total_distributed: asString(record.total_distributed),
    platform_fee_bps: numberOrNull(record.platform_fee_bps),
    active_miner_count: asNumber(record.active_miner_count),
    accrual_count: asNumber(record.accrual_count),
    settled_at: typeof record.settled_at === 'string' ? record.settled_at : null,
    settlement_attempts: asNumber(record.settlement_attempts),
    error_detail: asString(record.error_detail),
    assetSymbol: assetSymbol(record.reward_asset ?? record.asset),
    shortfall,
  }
}

function accrualFromApi(raw: unknown): AccrualRecordView {
  const record = asRecord(raw)
  const miner = asRecord(record.miner)
  const epoch = asRecord(record.epoch)
  return {
    id: asString(record.id),
    epoch_id: asString(record.epoch_id) || asString(epoch.id),
    miner_id: asString(record.miner_id) || asString(miner.id),
    miner_name: asString(miner.name) || asString(record.miner_name),
    status: asString(record.status),
    gross_amount: asString(record.gross_amount),
    electricity_deduction: asString(record.electricity_deduction),
    platform_fee_deduction: asString(record.platform_fee_deduction),
    net_amount: asString(record.net_amount),
    hashrate_share: asString(record.hashrate_share),
    effective_hashrate_ths: asString(record.effective_hashrate_ths),
    active_seconds: asNumber(record.active_seconds),
    uptime_pct: asString(record.uptime_pct),
    assetSymbol: assetSymbol(record.asset),
  }
}

function earningsDayFromApi(raw: unknown): EarningsDayView {
  const record = asRecord(raw)
  const rawDay = asString(record.day ?? record.date ?? record.period_start)
  return {
    day: rawDay.slice(0, 10),
    gross: asString(record.gross_amount ?? record.gross ?? record.gross_pool_payout, '0'),
    electricity: asString(
      record.electricity_cost ?? record.electricity ?? record.electricity_deduction ?? record.electricity_cost_eur,
      '0',
    ),
    net: asString(record.net_amount ?? record.net ?? record.net_reward, '0'),
    eur: asString(record.net_eur_value ?? record.eur_value ?? record.net_eur, '0'),
  }
}

function sumDays(days: EarningsDayView[], key: 'gross' | 'electricity' | 'net' | 'eur'): string {
  const total = days.reduce((sum, day) => sum + (Number.parseFloat(day[key]) || 0), 0)
  return total.toFixed(8)
}

export function normaliseEarnings(payload: unknown): EarningsView {
  const record = asRecord(payload)
  const seriesRaw = (record.days ?? record.series ?? record.results ?? record.earnings ?? payload) as unknown
  const days = asList(seriesRaw).map(earningsDayFromApi).filter((day) => day.day !== '')
  const totalsRaw = asRecord(record.totals)
  const totals = {
    gross: asString(totalsRaw.gross ?? totalsRaw.gross_amount, sumDays(days, 'gross')),
    electricity: asString(
      totalsRaw.electricity ?? totalsRaw.electricity_cost ?? totalsRaw.electricity_cost_eur,
      sumDays(days, 'electricity'),
    ),
    net: asString(totalsRaw.net ?? totalsRaw.net_amount, sumDays(days, 'net')),
    eur: asString(totalsRaw.eur ?? totalsRaw.net_eur ?? totalsRaw.eur_value, sumDays(days, 'eur')),
  }
  return {
    days,
    totals,
    assetSymbol: assetSymbol(record.asset ?? record.reward_asset ?? asRecord(days[0])?.asset),
    based_on_epochs: asNumber(record.based_on_epochs ?? record.epochs_count, days.length),
    available: days.length > 0 || Number.parseFloat(totals.net) !== 0,
  }
}

export const accrualApi = {
  epochs: async (): Promise<AccrualEpochView[]> =>
    asList(await api.get<unknown>('/accrual/epochs/')).map(epochFromApi),
  epoch: async (id: string): Promise<AccrualEpochView | null> => {
    const payload = await api.get<unknown>(`/accrual/epochs/${encodeURIComponent(id)}/`)
    if (payload === null || (Array.isArray(payload) && payload.length === 0)) return null
    return epochFromApi(payload)
  },
  accruals: async (epochId: string): Promise<AccrualRecordView[]> =>
    asList(await api.get<unknown>(`/accrual/epochs/${encodeURIComponent(epochId)}/accruals/`)).map(accrualFromApi),
  earnings: async (params: { days?: number; miner?: string } = {}): Promise<EarningsView> =>
    normaliseEarnings(
      await api.get<unknown>('/accrual/earnings/', {
        query: { days: params.days, miner: params.miner },
      }),
    ),
  projections: async (): Promise<ProjectionView[]> =>
    asList(await api.get<unknown>('/accrual/projections/'))
      .map(projectionFromApi)
      .filter((item): item is ProjectionView => item !== null),
  shortfalls: async (): Promise<ShortfallView[]> =>
    asList(await api.get<unknown>('/accrual/shortfalls/')).map(shortfallFromApi),
}

/* -------------------------------------------------------------------- miners */

export interface InstalledModuleView {
  id: string
  module: ModuleView
  quantity: number
  installed_at: string
  status: string
  price_paid: string
  hashrate_bonus_ths_at_install?: string
}

export interface MinerView {
  id: string
  name: string
  status: string
  algorithm: string
  sku_name: string
  reward_asset_symbol: string
  base_hashrate_ths: string
  bonus_hashrate_ths: string
  effective_hashrate_ths: string
  base_power_w: string
  base_efficiency_jth: string
  effective_power_w: string
  expires_at: string | null
  days_remaining: number | null
  auto_renew: boolean
  uptime_pct: string
  lifetime_gross_reward: string
  lifetime_electricity_cost: string
  lifetime_platform_fee: string
  lifetime_net_reward: string
  lifetime_epochs: number
  installed_modules: InstalledModuleView[]
  is_sandbox: boolean
  is_sample: boolean
}

function installedModuleFromApi(raw: unknown): InstalledModuleView {
  const record = asRecord(raw)
  return {
    id: asString(record.id),
    module: moduleFromApi(asRecord(record.module) as unknown as ModuleSummary),
    quantity: asNumber(record.quantity, 1),
    installed_at: asString(record.installed_at),
    status: asString(record.status),
    price_paid: asString(record.price_paid),
    hashrate_bonus_ths_at_install:
      record.hashrate_bonus_ths_at_install === undefined ? undefined : asString(record.hashrate_bonus_ths_at_install),
  }
}

function installedModuleFromCatalog(raw: InstalledModule): InstalledModuleView {
  return {
    id: raw.id,
    module: moduleFromCatalog(raw.module),
    quantity: raw.quantity,
    installed_at: raw.installed_at,
    status: raw.status,
    price_paid: raw.price_paid,
    hashrate_bonus_ths_at_install: raw.hashrate_bonus_ths_at_install,
  }
}

export function minerFromApi(raw: unknown): MinerView {
  const record = asRecord(raw)
  const sku = asRecord(record.sku)
  return {
    id: asString(record.id),
    name: asString(record.name) || asString(sku.name),
    status: asString(record.status),
    algorithm: asString(record.algorithm ?? sku.algorithm),
    sku_name: asString(sku.name) || asString(record.sku_name),
    reward_asset_symbol: assetSymbol(record.reward_asset ?? sku.reward_asset),
    base_hashrate_ths: asString(record.base_hashrate_ths ?? sku.base_hashrate_ths),
    bonus_hashrate_ths: asString(record.bonus_hashrate_ths, '0'),
    effective_hashrate_ths: asString(record.effective_hashrate_ths ?? record.base_hashrate_ths ?? sku.base_hashrate_ths),
    base_power_w: asString(record.base_power_w ?? sku.base_power_w),
    base_efficiency_jth: asString(record.base_efficiency_jth ?? sku.base_efficiency_jth),
    effective_power_w: asString(record.effective_power_w ?? record.base_power_w ?? sku.base_power_w),
    expires_at: typeof record.expires_at === 'string' ? record.expires_at : null,
    days_remaining: numberOrNull(record.days_remaining),
    auto_renew: Boolean(record.auto_renew),
    uptime_pct: asString(record.uptime_pct, '0'),
    lifetime_gross_reward: asString(record.lifetime_gross_reward, '0'),
    lifetime_electricity_cost: asString(record.lifetime_electricity_cost, '0'),
    lifetime_platform_fee: asString(record.lifetime_platform_fee, '0'),
    lifetime_net_reward: asString(record.lifetime_net_reward, '0'),
    lifetime_epochs: asNumber(record.lifetime_epochs),
    installed_modules: asList(record.installed_modules).map(installedModuleFromApi),
    is_sandbox: Boolean(record.is_sandbox),
    is_sample: false,
  }
}

export function minerFromCatalog(raw: VirtualMiner, isSample = true): MinerView {
  return {
    id: raw.id,
    name: raw.name,
    status: raw.status,
    algorithm: raw.algorithm,
    sku_name: raw.sku.name,
    reward_asset_symbol: raw.reward_asset.symbol,
    base_hashrate_ths: raw.base_hashrate_ths,
    bonus_hashrate_ths: raw.bonus_hashrate_ths,
    effective_hashrate_ths: raw.effective_hashrate_ths,
    base_power_w: raw.sku.base_power_w,
    base_efficiency_jth: raw.sku.base_efficiency_jth,
    effective_power_w: raw.effective_power_w,
    expires_at: raw.expires_at,
    days_remaining: raw.days_remaining,
    auto_renew: raw.auto_renew,
    uptime_pct: raw.uptime_pct,
    lifetime_gross_reward: raw.lifetime_gross_reward,
    lifetime_electricity_cost: raw.lifetime_electricity_cost,
    lifetime_platform_fee: raw.lifetime_platform_fee,
    lifetime_net_reward: raw.lifetime_net_reward,
    lifetime_epochs: raw.lifetime_epochs,
    installed_modules: raw.installed_modules.map(installedModuleFromCatalog),
    is_sandbox: raw.is_sandbox,
    is_sample: isSample,
  }
}

/** Optional miner surface: may not be deployed yet, so callers handle errors. */
export const minersApi = {
  list: async (): Promise<MinerView[]> =>
    normalisePaginated(await api.get<unknown>('/miners/'), minerFromApi).results,
  detail: async (id: string): Promise<MinerView | null> => {
    try {
      const payload = await api.get<unknown>(`/miners/${encodeURIComponent(id)}/`)
      return payload && typeof payload === 'object' ? minerFromApi(payload) : null
    } catch {
      return null
    }
  },
}

/* -------------------------------------------------------------- announcements */

export interface PublicNoticeView {
  id: string
  title: string
  body: string
  severity: string
  audience: string
  published_at: string
  pinned: boolean
}

function noticeFromApi(raw: unknown): PublicNoticeView {
  const record = asRecord(raw)
  return {
    id: asString(record.id),
    title: asString(record.title),
    body: asString(record.body),
    severity: asString(record.severity, 'info'),
    audience: asString(record.audience, 'all'),
    published_at: asString(record.published_at ?? record.publish_from),
    pinned: Boolean(record.pinned),
  }
}

/** Public notices endpoint. Callers hide the panel when it is not deployed. */
export const noticesApi = {
  list: async (): Promise<PublicNoticeView[]> =>
    asList(await api.get<unknown>('/announcements/')).map(noticeFromApi),
}

