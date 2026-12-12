import { useQuery } from '@tanstack/react-query'

import { api } from './api'
import { FALLBACK_COUNTRIES } from './countries'
import type { PlatformMeta } from './types'

/**
 * Platform metadata drives the onboarding tier ladder, the deposit wall and the
 * compliance notices. It is public and cached, so it is fetched once per session.
 */
export function usePlatformMeta() {
  return useQuery({
    queryKey: ['platform-meta'],
    queryFn: () => api.get<PlatformMeta>('/meta/'),
    staleTime: 5 * 60 * 1000,
    gcTime: 30 * 60 * 1000,
    retry: 2,
  })
}

/** Offline fallback so the shell still renders if the API is not running yet. */
export const FALLBACK_META: PlatformMeta = {
  platform: {
    name: 'CryptoMine',
    version: '0.1.0',
    jurisdiction: 'IE',
    casp_regulator: '',
    casp_licence_ref: '',
  },
  onboarding: {
    explore_without_deposit: true,
    tier_limits: [
      { tier: 0, label: 'Explore', deposit_cap_eur: 0, single_withdraw_limit_eur: 0, withdraw_enabled: false, rent_enabled: false },
      { tier: 1, label: 'Basic', deposit_cap_eur: 1000, single_withdraw_limit_eur: 0, withdraw_enabled: false, rent_enabled: true },
      { tier: 2, label: 'Verified', deposit_cap_eur: null, single_withdraw_limit_eur: 10000, withdraw_enabled: true, rent_enabled: true },
      { tier: 3, label: 'Enhanced', deposit_cap_eur: null, single_withdraw_limit_eur: null, withdraw_enabled: true, rent_enabled: true },
    ],
  },
  compliance: {
    travel_rule_threshold_eur: 1000,
    restricted_countries: [],
    kyc_retention_years: 5,
  },
  mining: {
    accrual_epoch_minutes: 1440,
    reward_mode_default: 'pro_rata_actual',
    yields_are_variable: true,
  },
  countries: FALLBACK_COUNTRIES,
}
