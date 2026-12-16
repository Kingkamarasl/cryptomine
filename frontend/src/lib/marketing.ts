/**
 * Public marketing helpers.
 *
 * The catalog preview on the landing page reads the same public endpoint the
 * marketplace will use (`GET /orders/skus/`). It is deliberately typed as a
 * *summary*: the public serializer exposes fewer fields than the full
 * `MinerSku` model, so pretending otherwise would hide a contract drift. When
 * the API is unavailable the page falls back to a small, explicitly labelled
 * illustrative set rather than inventing live-looking figures.
 */
import { useQuery } from '@tanstack/react-query'

import { api } from './api'

/** Shape returned by the public `GET /orders/skus/` serializer. */
export interface PublicSku {
  id: string
  slug: string
  name: string
  tier_name: string
  description: string
  algorithm: string
  base_hashrate_ths: string
  rental_price: string
  /** `day` | `week` | `month` | `year`; a plain string avoids coupling to enum drift. */
  billing_period: string
  min_term_periods: number
  max_term_periods: number
  requires_kyc_tier: number
  is_active: boolean
  sort_order: number
}

export function usePublicSkus() {
  return useQuery({
    queryKey: ['public-skus'],
    queryFn: () => api.get<PublicSku[]>('/orders/skus/'),
    staleTime: 5 * 60 * 1000,
    gcTime: 30 * 60 * 1000,
    retry: 1,
  })
}

/**
 * Offline example only. Values mirror the publicly described catalogue tiers,
 * but these figures are never presented as live availability or a yield claim.
 */
export const ILLUSTRATIVE_SKUS: PublicSku[] = [
  {
    id: 'illustrative-starter',
    slug: 'starter',
    name: 'Starter · 20 TH/s',
    tier_name: 'Starter',
    description: 'An entry-level slice of a metered SHA-256 rig.',
    algorithm: 'sha256',
    base_hashrate_ths: '20.000000',
    rental_price: '68.000000',
    billing_period: 'month',
    min_term_periods: 1,
    max_term_periods: 12,
    requires_kyc_tier: 1,
    is_active: true,
    sort_order: 1,
  },
  {
    id: 'illustrative-pro',
    slug: 'pro',
    name: 'Pro · 100 TH/s',
    tier_name: 'Pro',
    description: 'High-efficiency hardware with room for cooling and hashboard upgrades.',
    algorithm: 'sha256',
    base_hashrate_ths: '100.000000',
    rental_price: '320.000000',
    billing_period: 'month',
    min_term_periods: 1,
    max_term_periods: 12,
    requires_kyc_tier: 1,
    is_active: true,
    sort_order: 2,
  },
  {
    id: 'illustrative-enterprise',
    slug: 'enterprise',
    name: 'Enterprise · 500 TH/s',
    tier_name: 'Enterprise',
    description: 'A dedicated rack allocation on immersion-cooled hardware.',
    algorithm: 'sha256',
    base_hashrate_ths: '500.000000',
    rental_price: '1480.000000',
    billing_period: 'month',
    min_term_periods: 3,
    max_term_periods: 24,
    requires_kyc_tier: 2,
    is_active: true,
    sort_order: 3,
  },
]

export interface FaqItem {
  question: string
  answer: string
}

/** Answers avoid fixed-return language and state the regulatory position plainly. */
export const FAQ_ITEMS: FaqItem[] = [
  {
    question: 'Is this a savings account or an investment product?',
    answer:
      'No. You rent a measured slice of hashrate on hardware we own and operate. Rewards are a share of what the fleet actually mines after metered electricity and the platform fee. Capital committed to a rental term is not repayable on demand.',
  },
  {
    question: 'What return can I expect?',
    answer:
      'We do not advertise a fixed yield. Network difficulty, coin price, uptime and pool luck all move the outcome. Every epoch is published with the gross payout, the costs deducted and the amount distributed, so you can check the result rather than trust a rate.',
  },
  {
    question: 'Do I need to deposit or send identity documents to look around?',
    answer:
      'No. Explore mode runs on clearly labelled simulated data and collects no email, deposit or identity documents. Contact details are requested only when you want to deposit or rent, and identity verification is required before withdrawals.',
  },
  {
    question: 'What happens if the fleet underperforms?',
    answer:
      'A shortfall is recorded and disclosed in the epoch evidence, including its cause. We do not smooth losses over other epochs or present an averaged rate that hides them.',
  },
  {
    question: 'Are you authorised as a crypto asset service provider?',
    answer:
      'Not yet. MiCA / CASP authorisation is pending in our jurisdiction of operation and we do not claim to hold a licence. The current status is shown on this page and in your account.',
  },
  {
    question: 'How is my session and account protected?',
    answer:
      'Session cookies are httpOnly, state-changing requests carry a CSRF token, and time-based one-time codes can be enabled for sign-in. Withdrawals additionally require completed customer due diligence.',
  },
]
