import { api } from './api'

export interface CpanelDashboardSeriesPoint {
  date?: string
  count?: number
}

export interface CpanelDashboardLastEpoch {
  id?: string | number
  algorithm?: string
  status?: string
  period_end?: string | null
  distributable_amount?: string | number
  total_distributed?: string | number
}

export interface CpanelDashboardRecentAudit {
  id?: string | number
  action?: string
  actor_email?: string
  performed_at?: string | null
  reason?: string
}

export interface CpanelProviderHealth {
  email_backend?: string
  email_configured?: boolean
  sms_backend?: string
  sms_configured?: boolean
  custody_configured?: boolean
  field_encryption_configured?: boolean
}

export interface CpanelDashboard {
  series?: {
    signups?: CpanelDashboardSeriesPoint[]
    withdrawals?: CpanelDashboardSeriesPoint[]
    kyc_cases?: CpanelDashboardSeriesPoint[]
  }
  last_epoch?: CpanelDashboardLastEpoch | null
  recent_audit?: CpanelDashboardRecentAudit[]
  provider_health?: CpanelProviderHealth
}

export interface CpanelOverview {
  staff: { email: string; is_superuser: boolean }
  counts: Record<string, number>
  risk: Record<string, number>
  queues?: {
    withdrawals_awaiting_first: number
    withdrawals_awaiting_second: number
    withdrawals_oldest_pending_at: string | null
    kyc_open: number
    kyc_overdue: number
    failed_webhooks_24h: number
  }
  dashboard?: CpanelDashboard
}

export interface CpanelSearchUser {
  id: string | number
  email?: string
  status?: string
  kyc_tier?: number | string
  is_staff?: boolean
}

export interface CpanelSearchMiner {
  id: string | number
  name?: string
  user_email?: string
  status?: string
  hardware_class?: string
}

export interface CpanelSearchWithdrawal {
  id: string | number
  user_email?: string
  asset?: string
  amount?: string | number
  status?: string
}

export interface CpanelSearchKyc {
  id: string | number
  user_email?: string
  tier?: number | string
  status?: string
}

export interface CpanelSearchResults {
  query?: string
  users?: CpanelSearchUser[]
  miners?: CpanelSearchMiner[]
  withdrawals?: CpanelSearchWithdrawal[]
  kyc?: CpanelSearchKyc[]
}

export interface Paginated<T> {
  count: number
  next: string | null
  previous: string | null
  results: T[]
}

export interface CpanelUser {
  id: string
  email: string
  status: string
  kyc_tier: number
  is_staff: boolean
  is_superuser: boolean
  mfa_enabled: boolean
  groups: string[]
  can_withdraw: boolean
  can_rent: boolean
  country_of_residence: string
  created_at: string
  last_login: string | null
}

export interface CpanelMiner {
  id: string
  user_email: string
  sku_id: string
  sku_name: string
  sku_slug: string
  name: string
  hardware_class: 'asic' | 'gpu' | 'cpu'
  reference_hardware: string
  status: string
  algorithm: string
  reward_asset: string
  base_hashrate_ths: string
  bonus_hashrate_ths: string
  effective_hashrate_ths: string
  base_power_w: string
  bonus_power_w: string
  effective_power_w: string
  effective_efficiency_jth: string
  term_periods: number
  billing_period: string
  auto_renew: boolean
  provisioned_at: string | null
  started_at: string | null
  expires_at: string | null
  uptime_pct: string
  is_sandbox: boolean
  notes: string
  allocation_note: string
  created_at: string
}

export interface CpanelMinerSku {
  id: string
  name: string
  slug: string
  tier_name: string
  description: string
  marketing_summary: string
  image_url: string
  hardware_class: 'asic' | 'gpu' | 'cpu'
  hardware_class_label: string
  reference_hardware: string
  algorithm: string
  reward_asset: string
  rental_asset: string
  base_hashrate_ths: string
  base_power_w: string
  base_efficiency_jth: string
  rental_price: string
  billing_period: string
  min_term_periods: number
  max_term_periods: number
  auto_renew_default: boolean
  reward_mode: string
  fixed_daily_reward: string
  platform_fee_bps: number
  electricity_fee_bps: number
  meter_electricity: boolean
  pool_fee_passthrough: boolean
  total_supply: number | null
  sold_count: number
  capacity_remaining: number | null
  requires_kyc_tier: number
  restricted_countries: string[]
  is_featured: boolean
  is_active: boolean
  available_from: string | null
  available_until: string | null
  specs: Record<string, unknown>
  sort_order: number
  created_at: string
  updated_at: string
}

export interface CpanelAssetOption {
  id: string
  symbol: string
  chain: string
  name: string
  slug: string
  status: string
  reward_asset: boolean
  rent_payment_enabled: boolean
}

export interface CpanelWithdrawal {
  id: string
  user_email: string
  asset: string
  amount: string
  status: string
  destination_address: string
  eur_value: string
  requires_manual_approval: boolean
  risk_flags: string[]
  risk_score: number
  approved_by: string | null
  approved_at: string | null
  second_approved_by: string | null
  second_approved_at: string | null
  requested_at: string
}

export interface CpanelKyc {
  id: string
  user_email: string
  tier: number
  status: string
  risk_level: string
  risk_score: number
  submitted_at: string | null
  is_overdue: boolean
  is_pep: boolean
  edd_required: boolean
}

export interface WithdrawalInspection {
  withdrawal: {
    id: string
    user_email: string
    asset: string
    amount: string
    network_fee: string
    platform_fee: string
    total_debited: string
    eur_value: string
    status: string
    destination_address: string
    address_type: string
    requested_at: string
    requested_ip: string | null
    approved_by: string | null
    approved_at: string | null
    second_approved_by: string | null
    second_approved_at: string | null
    requires_manual_approval: boolean
    risk_flags: string[]
    risk_score: number
    travel_rule_required: boolean
    kyc_tier_at_request: number
    notes: string
    has_hold_entry: boolean
    has_settlement_entry: boolean
  }
  customer: {
    id: string
    email: string
    status: string
    kyc_tier: number
    mfa_enabled: boolean
    mfa_required: boolean
    risk_score: number
    withdrawal_lock_until: string | null
    created_at: string
    last_login: string | null
  }
  kyc: {
    case_id: string | null
    tier: number | null
    status: string | null
    risk_level: string | null
    is_pep: boolean | null
    edd_required: boolean | null
    decided_at: string | null
  }
  balances: { asset: string | null; account_type: string; available: string }[]
  funding: {
    withdrawal_eur: string
    credited_deposits_eur: string
    posted_mining_eur: string
    combined_eur: string
    deposit_coverage_pct: string
    mining_coverage_pct: string
    combined_coverage_pct: string
  }
  deposits: {
    credited_eur_total: string
    recent: {
      id: string
      asset: string
      amount: string
      status: string
      confirmations: string
      eur_value_at_credit: string
      first_seen_at: string
      credited_at: string | null
      swept_at: string | null
      requires_review: boolean
      risk_flags: string[]
    }[]
  }
  earnings: {
    recent_net_total: string
    recent_net_eur_total: string
    lifetime_posted_eur_total: string
    recent: { id: string; epoch_id: string; asset: string; net_amount: string; status: string; posted_at: string | null; hashrate_share: string }[]
  }
  travel_rule: {
    id: string
    originator_name: string
    originator_country: string
    beneficiary_name: string
    beneficiary_account: string
    beneficiary_country: string
    beneficiary_is_self_hosted: boolean
    beneficiary_vasp_name: string
    transmission_status: string
  } | null
  security_events: { event_type: string; severity: string; description: string; created_at: string }[]
  checks: Record<string, boolean>
  all_checks_pass: boolean
}

export interface CpanelSetting {
  key: string
  category: string
  value_type: string
  value: string
  is_sensitive: boolean
  description: string
  requires_dual_authorisation: boolean
  pending_value: string
  version: number
}

export interface CpanelAudit {
  id: string
  performed_at: string
  actor: string
  category: string
  action: string
  description: string
  target_model: string
  target_id: string
  reason: string
  eur_impact: string
  before_state: Record<string, unknown>
  after_state: Record<string, unknown>
}

export interface ProviderConfig {
  smtp_host: string
  smtp_port: number
  smtp_username: string
  smtp_password_configured: boolean
  smtp_use_tls: boolean
  smtp_use_ssl: boolean
  email_from_address: string
  sms_provider: string
  sms_account_id: string
  sms_secret_configured: boolean
  sms_from_number: string
  fystack_base_url: string
  fystack_api_key_configured: boolean
  fystack_api_secret_configured: boolean
  fystack_webhook_public_key: string
  fystack_treasury_wallet_id: string
  fystack_sweep_task_id: string
  fystack_user_wallet_type: string
  updated_at: string | null
}

export interface CpanelConfig {
  email: { backend: string; from: string; configured: boolean }
  sms: { backend: string; sender: string; configured: boolean }
  custody: {
    base_url: string
    api_key_configured: boolean
    api_secret_configured: boolean
    webhook_key_configured: boolean
    treasury_configured?: boolean
    sweep_configured?: boolean
    treasury_wallet_id_configured?: boolean
    sweep_task_id_configured?: boolean
    treasury_wallet_id?: string
    sweep_task_id?: string
  }
  treasury_configured?: boolean
  sweep_configured?: boolean
  field_encryption: { configured: boolean }
  media: { root: string; url: string }
}

export interface CpanelUsersParams {
  search?: string
  status?: string
  kyc_tier?: string | number
  is_staff?: string | boolean
  page?: number
  page_size?: number
}

export interface CpanelWithdrawalsParams {
  status?: string
  search?: string
  page?: number
  page_size?: number
}

export interface CpanelKycParams {
  status?: string
  risk_level?: string
  overdue?: boolean | string
  page?: number
  page_size?: number
}

export interface CpanelAuditParams {
  action?: string
  actor?: string
  category?: string
  from?: string
  to?: string
  page?: number
  page_size?: number
}

export interface CpanelMinersParams {
  page?: number
  page_size?: number
  status?: string
  [key: string]: string | number | boolean | undefined
}

export interface CpanelRig {
  id: string
  name: string
  serial_number: string
  facility_code: string | null
  facility_name: string | null
  facility_country: string | null
  make: string
  model: string
  algorithm: string
  nominal_hashrate_ths: string
  measured_hashrate_ths: string
  power_draw_w: string
  efficiency_jth: string
  status: string
  operating_mode: string
  fan_mode: string
  manual_fan_pct: number
  temp_limit_c: number
  fault_state: string
  fault_board: number | null
  fault_details: string
  fault_injected_at: string | null
  is_sellable: boolean
  sellable_hashrate_ths: string
  sim_state: Record<string, unknown>
  allocated_miner_count: number
  active_allocated_hashrate_ths: string
  reserved_hashrate_ths: string
  collector_url?: string
  telemetry_secret_configured?: boolean
  last_collector_at?: string | null
  last_collector_status?: string
  last_collector_error?: string
  management_ip: string | null
  firmware_version: string
  deployed_at: string | null
  created_at: string
  updated_at: string
}

export interface LegacyAllocationCurrentRig {
  id: string
  name: string
  serial_number: string
  facility_code: string
  status: string
  allocated_hashrate_ths: string
  conservative_legacy_claim: boolean
}

export interface LegacyAllocationMiner {
  id: string
  user_email: string
  miner_name: string
  sku_name: string
  algorithm: string
  status: string
  effective_hashrate_ths: string
  expires_at: string | null
  created_at: string
  current_rigs: LegacyAllocationCurrentRig[]
}

export interface LegacyAllocationRigCandidate {
  id: string
  name: string
  serial_number: string
  facility_code: string
  facility_name: string
  country: string
  algorithm: string
  status: string
  fresh_real_hashrate_ths: string
  committed_hashrate_ths: string
  available_hashrate_ths: string
  telemetry_source: string
}

export interface LegacyAllocationQueue {
  unbacked_miners: LegacyAllocationMiner[]
  eligible_rigs: LegacyAllocationRigCandidate[]
  selected_miner_id: string | null
  manual_review_required: number
}

export interface LegacyAllocationInput {
  allocations: { rig_id: string; hashrate_ths: string }[]
  reason: string
}

export interface LegacyAllocationResult {
  miner_id: string
  status: string
  effective_hashrate_ths: string
  allocated_hashrate_ths: string
  allocations: {
    allocation_id: string
    rig_id: string
    rig_name: string
    hashrate_ths: string
  }[]
}

export interface PhysicalAllocationLedgerItem {
  id: string
  rig_id: string
  rig_name: string
  rig_serial_number: string
  facility_code: string
  facility_name: string
  facility_country: string
  miner_id: string | null
  miner_name: string
  user_email: string | null
  order_id: string | null
  unit_index: number
  hashrate_ths: string
  status: 'reserved' | 'active' | 'released' | string
  reserved_until: string
  activated_at: string | null
  released_at: string | null
  release_reason: string
  created_at: string
}


export interface CpanelFleetOperationsRig {
  id: string
  name: string
  serial_number: string
  status: string
  algorithm: string
  measured_hashrate_ths: string
  telemetry_source: string
  telemetry_recorded_at: string | null
  real_telemetry_fresh: boolean
  collector_status: string
  collector_at: string | null
  collector_error: string
  active_maintenance: boolean
}

export interface CpanelFleetOperationsFacility {
  id: string
  code: string
  name: string
  country: string
  status: string
  counts: Record<string, number>
  active_maintenance_windows: number
  rigs: CpanelFleetOperationsRig[]
}

export interface CpanelFleetOperations {
  generated_at: string
  telemetry_freshness_minutes: number
  totals: Record<string, number>
  facilities: CpanelFleetOperationsFacility[]
}

export interface CpanelRigControlParams {
  operating_mode?: 'eco' | 'normal' | 'turbo'
  fan_mode?: 'auto' | 'manual' | 'max'
  manual_fan_pct?: number
  temp_limit_c?: number
  reason: string
}

export interface CpanelRigFaultParams {
  fault_state?: 'none' | 'thermal' | 'performance' | 'board'
  fault_board?: number | null
  fault_details?: string
  reason: string
}

export interface CpanelMfaStatus {
  mfa_enabled: boolean
  mfa_required: boolean
  confirmed_devices: number
}

export interface CpanelAnnouncement {
  id: string
  title: string
  body: string
  severity: string
  audience: string
  is_published: boolean
  pinned: boolean
  requires_acknowledgement: boolean
  publish_from: string
  publish_until: string | null
}

export interface CpanelKycDocument {
  id: string
  document_type: string
  status: string
  issuing_country: string
  full_name_on_document: string
  expiry_date: string | null
  rejection_reason: string
  image_url: string | null
}

export const cpanelApi = {
  overview: () => api.get<CpanelOverview>('/backoffice/cpanel/overview/'),
  search: (q: string) =>
    api.get<CpanelSearchResults>('/backoffice/cpanel/search/', { query: { q } }),
  users: (search = '', params: CpanelUsersParams = {}) =>
    api.get<Paginated<CpanelUser>>('/backoffice/cpanel/users/', {
      query: {
        search: params.search ?? search,
        status: params.status,
        kyc_tier: params.kyc_tier,
        is_staff: params.is_staff,
        page: params.page,
        page_size: params.page_size,
      },
    }),
  setUserStatus: (id: string, status: string, reason: string) =>
    api.patch<{ id: string; status: string }>(`/backoffice/cpanel/users/${id}/`, { status, reason }),
  setUserRole: (id: string, payload: Record<string, unknown>) =>
    api.patch<Record<string, unknown>>(`/backoffice/cpanel/users/${id}/role/`, payload),
  miners: (search = '', pageSize = 25, params: CpanelMinersParams = {}) =>
    api.get<Paginated<CpanelMiner>>('/backoffice/cpanel/miners/', {
      query: { ...params, search: params.search ?? search, page_size: params.page_size ?? pageSize },
    }),
  setMinerStatus: (id: string, status: string, reason: string) =>
    api.patch<{ id: string; status: string }>(`/backoffice/cpanel/miners/${id}/`, { status, reason }),
  updateMiner: (id: string, payload: Record<string, unknown>) =>
    api.patch<CpanelMiner>(`/backoffice/cpanel/miners/${id}/`, payload),
  provisionMiner: (payload: Record<string, unknown>) =>
    api.post<CpanelMiner>('/backoffice/cpanel/miners/', payload),
  minerSkus: () => api.get<CpanelMinerSku[]>('/backoffice/cpanel/miner-skus/'),
  createMinerSku: (payload: Record<string, unknown>) =>
    api.post<CpanelMinerSku>('/backoffice/cpanel/miner-skus/', payload),
  updateMinerSku: (id: string, payload: Record<string, unknown>) =>
    api.patch<CpanelMinerSku>(`/backoffice/cpanel/miner-skus/${id}/`, payload),
  fleetOperations: () => api.get<CpanelFleetOperations>('/backoffice/cpanel/fleet/operations/'),
  rigs: (params: { status?: string; facility?: string; algorithm?: string; search?: string } = {}) =>
    api.get<CpanelRig[]>('/backoffice/cpanel/rigs/', { query: params }),
  physicalAllocationLedger: (params: { status?: string; search?: string; rig_id?: string; miner_id?: string; page?: number; page_size?: number } = {}) =>
    api.get<Paginated<PhysicalAllocationLedgerItem>>('/backoffice/cpanel/allocations/', { query: params }),
  legacyAllocationQueue: (minerId?: string) =>
    api.get<LegacyAllocationQueue>('/backoffice/cpanel/allocations/reconciliation/', {
      query: { miner_id: minerId },
    }),
  reconcileLegacyAllocations: (minerId: string, payload: LegacyAllocationInput) =>
    api.post<LegacyAllocationResult>(
      `/backoffice/cpanel/allocations/reconciliation/${minerId}/`,
      payload,
    ),
  updateRigControls: (id: string, payload: CpanelRigControlParams) =>
    api.patch<CpanelRig>(`/backoffice/cpanel/rigs/${id}/`, payload),
  injectRigFault: (id: string, payload: CpanelRigFaultParams) =>
    api.post<CpanelRig>(`/backoffice/cpanel/rigs/${id}/`, payload),
  assets: () => api.get<CpanelAssetOption[]>('/pricing/assets/'),
  withdrawals: (params: CpanelWithdrawalsParams = {}) =>
    api.get<Paginated<CpanelWithdrawal>>('/backoffice/cpanel/withdrawals/', {
      query: { status: params.status, search: params.search, page: params.page, page_size: params.page_size },
    }),
  kyc: (status = '', params: CpanelKycParams = {}) =>
    api.get<Paginated<CpanelKyc>>('/backoffice/cpanel/kyc/', {
      query: {
        status: params.status ?? status,
        risk_level: params.risk_level,
        overdue: params.overdue,
        page: params.page,
        page_size: params.page_size,
      },
    }),
  decideKyc: (id: string, decision: 'approve' | 'reject' | 'assign' | 'escalate', payload: Record<string, unknown>) =>
    api.post<{ id: string; status: string }>(`/backoffice/cpanel/kyc/${id}/${decision}/`, payload),
  kycDocuments: (caseId: string) =>
    api.get<{ results: CpanelKycDocument[] }>(`/backoffice/cpanel/kyc/${caseId}/documents/`),
  decideKycDocument: (id: string, decision: 'accept' | 'reject', reason = '') =>
    api.post<{ id: string; status: string }>(`/backoffice/cpanel/kyc/documents/${id}/${decision}/`, { reason }),
  mfaStatus: () => api.get<CpanelMfaStatus>('/backoffice/cpanel/mfa/status/'),
  decideWithdrawal: (id: string, decision: 'approve' | 'reject', reason: string) =>
    api.post<{
      id: string
      status: string
      requires_second_approval: boolean
      tx_hash: string
      notes: string
    }>(`/backoffice/cpanel/withdrawals/${id}/${decision}/`, { reason }),
  inspectWithdrawal: (id: string) =>
    api.get<WithdrawalInspection>(`/backoffice/cpanel/withdrawals/${id}/inspect/`),
  settings: () => api.get<{ results: CpanelSetting[] }>('/backoffice/cpanel/settings/'),
  updateSetting: (key: string, value: string, reason: string) =>
    api.patch<{ key: string; pending: boolean; version: number }>(`/backoffice/cpanel/settings/${key}/`, { value, reason }),
  approveSetting: (key: string, reason: string) =>
    api.post<{ key: string; version: number }>(`/backoffice/cpanel/settings/${key}/approve/`, { reason }),
  announcements: () => api.get<{ results: CpanelAnnouncement[] }>('/backoffice/cpanel/announcements/'),
  createAnnouncement: (payload: Record<string, unknown>) =>
    api.post<{ id: string; title: string }>('/backoffice/cpanel/announcements/', payload),
  updateAnnouncement: (id: string, payload: Record<string, unknown>) =>
    api.patch<{ id: string; title: string }>(`/backoffice/cpanel/announcements/${id}/`, payload),
  archiveAnnouncement: (id: string) =>
    api.delete<{ id: string; archived: boolean; is_published: boolean }>(`/backoffice/cpanel/announcements/${id}/`),
  audit: (params: CpanelAuditParams = {}) =>
    api.get<Paginated<CpanelAudit>>('/backoffice/cpanel/audit/', {
      query: {
        action: params.action,
        actor: params.actor,
        category: params.category,
        from: params.from,
        to: params.to,
        page: params.page,
        page_size: params.page_size,
      },
    }),
  config: () => api.get<CpanelConfig>('/backoffice/cpanel/config/'),
  providers: () => api.get<ProviderConfig>('/backoffice/cpanel/providers/'),
  updateProviders: (payload: Record<string, unknown>) =>
    api.patch<ProviderConfig>('/backoffice/cpanel/providers/', payload),
  testEmail: (payload: { to: string; reason: string }) =>
    api.post<{ sent: boolean; backend: string; to: string }>('/backoffice/cpanel/email/test/', payload),
  testSms: (payload: { phone: string; reason: string }) =>
    api.post<{ sent: boolean; backend: string; to: string; delivered?: boolean }>('/backoffice/cpanel/sms/test/', payload),
}
