/**
 * Types mirroring the Django models.
 *
 * These are hand-maintained to match the models in `backend/apps/<app>/models.py`.
 * Milestone 3 replaces them with types generated from the OpenAPI schema
 * (`/api/schema/`) so the two cannot drift silently.
 */

import type { CountryOption } from './countries'

export type ChainType = 'evm' | 'sol' | 'tron' | 'btc'

export type UserStatus = 'pending' | 'active' | 'suspended' | 'frozen' | 'closed' | 'banned'

export type KycTier = 0 | 1 | 2 | 3

export interface User {
  id: string
  email: string
  phone: string
  first_name: string
  last_name: string
  display_name: string
  status: UserStatus
  kyc_tier: KycTier
  kyc_approved_at: string | null
  country_of_residence: string
  email_verified_at: string | null
  phone_verified_at: string | null
  mfa_enabled: boolean
  is_staff: boolean
  is_superuser: boolean
  /** True until the first real deposit; enables the sandbox dashboard. */
  is_exploring: boolean
  onboarding_step: string
  referral_code: string | null
  can_transact: boolean
  can_withdraw: boolean
  can_rent: boolean
  created_at: string
}

export interface TierLimits {
  tier: number
  label: string
  deposit_cap_eur: number | null
  /** Per-transfer withdrawal ceiling. Null means unlimited. */
  single_withdraw_limit_eur: number | null
  withdraw_enabled: boolean
  rent_enabled: boolean
}

export interface PlatformMeta {
  platform: {
    name: string
    version: string
    jurisdiction: string
    casp_regulator: string
    casp_licence_ref: string
  }
  onboarding: {
    explore_without_deposit: boolean
    tier_limits: TierLimits[]
  }
  compliance: {
    travel_rule_threshold_eur: number
    restricted_countries: string[]
    kyc_retention_years: number
  }
  mining: {
    accrual_epoch_minutes: number
    reward_mode_default: string
    /**
     * Always true on this platform. Rewards track what the fleet actually mined,
     * so they vary with difficulty, uptime and price. The UI must never render a
     * fixed yield figure without also rendering this fact.
     */
    yields_are_variable: boolean
  }
  /** Global ISO country list (backend-owned, via /meta/). */
  countries: CountryOption[]
}

export type AssetStatus = 'enabled' | 'deposit_only' | 'withdraw_only' | 'delisted' | 'maintenance'

export interface Asset {
  id: string
  symbol: string
  chain: ChainType
  name: string
  slug: string
  decimals: number
  is_native: boolean
  status: AssetStatus
  deposit_enabled: boolean
  withdraw_enabled: boolean
  rent_payment_enabled: boolean
  reward_asset: boolean
  confirmations_required: number
  min_deposit_credit: string
  min_withdrawal: string
  withdrawal_fee_flat: string
  last_known_rate: string
  reference_currency: string
}

export type RewardMode = 'pro_rata_actual' | 'fixed_rate'
export type BillingPeriod = 'day' | 'week' | 'month' | 'year'

export interface MinerSku {
  id: string
  name: string
  slug: string
  tier_name: string
  description: string
  marketing_summary: string
  image_url: string
  algorithm: string
  reward_asset: Asset
  base_hashrate_ths: string
  base_power_w: string
  base_efficiency_jth: string
  rental_asset: Asset
  rental_price: string
  billing_period: BillingPeriod
  min_term_periods: number
  max_term_periods: number
  reward_mode: RewardMode
  platform_fee_bps: number
  meter_electricity: boolean
  total_supply: number | null
  sold_count: number
  capacity_remaining: number | null
  requires_kyc_tier: number
  is_featured: boolean
  specs: Record<string, unknown>
}

export type ModuleType = 'gpu' | 'ram' | 'psu' | 'cooling' | 'storage' | 'asic_board' | 'firmware' | 'network'

export interface HardwareModule {
  id: string
  name: string
  slug: string
  module_type: ModuleType
  tier_label: string
  description: string
  hashrate_bonus_ths: string
  efficiency_multiplier: string
  power_draw_w_delta: string
  price: string
  price_asset: Asset
  max_per_miner: number
  requires_module: HardwareModule | null
  specs: Record<string, unknown>
}

export type VirtualMinerStatus =
  | 'provisioning'
  | 'active'
  | 'paused'
  | 'suspended'
  | 'expired'
  | 'terminated'

export interface VirtualMiner {
  id: string
  user: string
  sku: MinerSku
  name: string
  status: VirtualMinerStatus
  algorithm: string
  reward_asset: Asset
  base_hashrate_ths: string
  bonus_hashrate_ths: string
  effective_hashrate_ths: string
  effective_power_w: string
  expires_at: string | null
  days_remaining: number | null
  auto_renew: boolean
  lifetime_gross_reward: string
  lifetime_electricity_cost: string
  lifetime_platform_fee: string
  lifetime_net_reward: string
  lifetime_epochs: number
  uptime_pct: string
  is_sandbox: boolean
  installed_modules: InstalledModule[]
}

export interface InstalledModule {
  id: string
  module: HardwareModule
  quantity: number
  installed_at: string
  status: 'installed' | 'removed' | 'failed'
  price_paid: string
  /**
   * Snapshot of the module's effect at install time. If the catalogue row is
   * later rebalanced, the customer keeps the effect they actually bought.
   */
  hashrate_bonus_ths_at_install?: string
  power_delta_w_at_install?: string
  efficiency_multiplier_at_install?: string
}

export type DepositStatus =
  | 'detected'
  | 'pending'
  | 'confirmed'
  | 'credited'
  | 'ignored'
  | 'failed'
  | 'returned'

export interface Deposit {
  id: string
  asset: Asset
  tx_hash: string
  amount: string
  confirmations: number
  confirmations_required: number
  status: DepositStatus
  first_seen_at: string
  credited_at: string | null
  explorer_url: string
  is_sandbox: boolean
}

export type WithdrawalStatus =
  | 'draft'
  | 'pending_approval'
  | 'approved'
  | 'processing'
  | 'broadcast'
  | 'confirmed'
  | 'rejected'
  | 'failed'
  | 'reversed'

export interface Withdrawal {
  id: string
  asset: Asset
  destination_address: string
  amount: string
  network_fee: string
  total_debited: string
  status: WithdrawalStatus
  requested_at: string
  confirmed_at: string | null
  travel_rule_required: boolean
  explorer_url: string
}

export interface DepositAddress {
  id: string
  asset: Asset
  address: string
  address_type: ChainType
  qr_code_url: string
  is_primary: boolean
}

export interface Balance {
  asset: Asset
  available: string
  pending: string
  eur_value: string
}

export type CaseStatus =
  | 'not_started'
  | 'draft'
  | 'submitted'
  | 'in_review'
  | 'info_requested'
  | 'approved'
  | 'rejected'
  | 'expired'
  | 'cancelled'

export interface VerificationCase {
  id: string
  tier: number
  status: CaseStatus
  submitted_at: string | null
  decided_at: string | null
  review_due_at: string | null
  rejection_reason: string
  rejection_code: string
  risk_level: 'low' | 'medium' | 'high' | 'prohibited'
  is_pep: boolean
  expires_at: string | null
  documents: IdentityDocument[]
}

export interface IdentityDocument {
  id: string
  document_type: string
  status: string
  issuing_country: string
  expiry_date: string | null
  rejection_reason: string
}

export type EntryType =
  | 'deposit'
  | 'withdrawal'
  | 'withdrawal_fee'
  | 'rental_fee'
  | 'hardware_purchase'
  | 'renewal'
  | 'refund'
  | 'mining_reward'
  | 'electricity_cost'
  | 'platform_fee'
  | 'adjustment'
  | 'sandbox_grant'

export interface LedgerLine {
  id: string
  entry_type: EntryType
  description: string
  asset: Asset
  amount: string
  eur_value: string
  posted_at: string
  status: 'draft' | 'posted' | 'reversed' | 'failed'
}

export interface EpochSummary {
  id: string
  algorithm: string
  period_start: string
  period_end: string
  status: string
  fleet_hashrate_avg_ths: string
  fleet_uptime_pct: string
  gross_pool_payout: string
  distributable_amount: string
  total_distributed: string
  active_miner_count: number
  settled_at: string | null
}

export interface RewardProjection {
  sku: MinerSku
  asset: Asset
  projected_daily_net: string
  projected_daily_net_eur: string
  min_daily_net: string
  max_daily_net: string
  confidence: 'low' | 'medium' | 'high'
  based_on_epochs: number
  assumptions: Record<string, unknown>
}

export interface Paginated<T> {
  count: number
  next: string | null
  previous: string | null
  results: T[]
}

/** Envelope produced by `apps.common.exceptions.api_exception_handler`. */
export interface ApiErrorBody {
  error: {
    code: string
    message: string
    details: Record<string, unknown>
  }
  request_id: string
}
