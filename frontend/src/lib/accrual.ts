import { api } from './api'

export interface AccrualAsset {
  id: string
  symbol: string
  slug?: string
  name?: string
  decimals?: number
}

export interface EpochRewardPool {
  id: string
  asset: AccrualAsset
  is_primary: boolean
  amount_available: string
  amount_reserved: string
  amount_distributed: string
  eur_value: string
  settled_at: string | null
}

export interface AccrualEpoch {
  id: string
  algorithm: string
  reward_asset: AccrualAsset
  period_start: string
  period_end: string
  duration_seconds: number
  status: string
  fleet_hashrate_avg_ths: string
  fleet_hashrate_nominal_ths: string
  fleet_uptime_pct: string
  gross_pool_payout: string
  gross_pool_payout_eur: string
  pool_fee_deducted: string
  electricity_cost: string
  electricity_cost_in_asset: string
  distributable_amount: string
  platform_fee_amount: string
  platform_fee_bps: number
  total_distributed: string
  total_platform_fee_taken: string
  total_electricity_deducted: string
  undistributed_residual: string
  sold_hashrate_avg_ths: string
  active_miner_count: number
  accrual_count: number
  hashrate_seconds_total: string
  eur_rate_used: string
  closed_at: string | null
  settled_at: string | null
  error_detail?: string
  reward_pools?: EpochRewardPool[]
}

export interface EarningsDailySummary {
  id: string
  day: string
  asset: AccrualAsset
  gross_amount: string
  electricity_cost_eur: string
  platform_fee: string
  net_amount: string
  net_eur_value: string
  active_miners: number
  total_hashrate_ths: string
  avg_uptime_pct: string
  epochs_settled: number
}

export interface RewardProjection {
  id: string
  sku: { id: string; name: string; slug: string; algorithm: string; reward_mode?: string }
  asset: AccrualAsset
  hashrate_ths: string
  based_on_epochs: number
  window_start: string | null
  window_end: string | null
  projected_daily_gross: string
  projected_daily_electricity: string
  projected_daily_platform_fee: string
  projected_daily_net: string
  projected_daily_net_eur: string
  min_daily_net: string
  max_daily_net: string
  stddev_daily_net: string
  confidence: string
  computed_at: string
  is_stale: boolean
  assumptions?: Record<string, unknown>
}

export interface ShortfallEvent {
  id: string
  epoch: string
  asset: AccrualAsset
  expected_distributable: string
  actual_distributable: string
  shortfall_amount: string
  shortfall_eur: string
  shortfall_pct: string
  reason: string
  detail: string
  affected_user_count: number
  affected_miner_count: number
  resolution: string
  customer_disclosure_published: boolean
  detected_at: string
}

export interface AccrualResults<T> {
  results: T[]
  count: number
  data_source?: string
}

export const accrualApi = {
  epochs: (limit = 24, status?: string) =>
    api.get<AccrualResults<AccrualEpoch>>('/accrual/epochs/', { query: { limit, status } }),
  epoch: (id: string) => api.get<AccrualEpoch>(`/accrual/epochs/${id}/`),
  epochAccruals: (id: string, limit = 50) =>
    api.get<AccrualResults<Record<string, unknown>>>(`/accrual/epochs/${id}/accruals/`, { query: { limit } }),
  earnings: (limit = 365) => api.get<AccrualResults<EarningsDailySummary>>('/accrual/earnings/', { query: { limit } }),
  projections: (sku?: string, limit = 50) =>
    api.get<AccrualResults<RewardProjection>>('/accrual/projections/', { query: { sku, limit } }),
  shortfalls: (limit = 24, open = false) =>
    api.get<AccrualResults<ShortfallEvent>>('/accrual/shortfalls/', { query: { limit, open } }),
}
