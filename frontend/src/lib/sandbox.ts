/**
 * Explore-mode sandbox data.
 *
 * These numbers are simulated and are labelled as such at every point of
 * display. The sandbox exists so a visitor can understand the product before
 * depositing anything or providing any identity data - which is also the
 * compliance-correct order: tier 0 collects nothing, so nothing needs a lawful
 * basis yet.
 *
 * Nothing here is fetched from or written to the backend. Server-side, sandbox
 * balances live in their own ledger namespace (`sandbox:<user>:<asset>`) so a
 * bug in the demo path cannot create a claim on real funds.
 */
import type { Balance, Deposit, LedgerLine, VirtualMiner } from './types'

const asAsset = (symbol: string, chain: 'evm' | 'sol' | 'tron' | 'btc', decimals: number) => ({
  id: `sandbox-${symbol.toLowerCase()}-${chain}`,
  symbol,
  chain,
  name: symbol,
  slug: `${symbol.toLowerCase()}-${chain}`,
  decimals,
  is_native: chain === 'btc' || symbol === 'ETH',
  status: 'enabled' as const,
  deposit_enabled: true,
  withdraw_enabled: true,
  rent_payment_enabled: true,
  reward_asset: true,
  confirmations_required: 2,
  min_deposit_credit: '0',
  min_withdrawal: '0',
  withdrawal_fee_flat: '0',
  last_known_rate: '0',
  reference_currency: 'EUR',
})

export const SANDBOX_BTC = asAsset('BTC', 'btc', 8)
export const SANDBOX_USDT = asAsset('USDT', 'tron', 6)

export const SANDBOX_BALANCES: Balance[] = [
  { asset: SANDBOX_USDT, available: '1250.000000', pending: '0.000000', eur_value: '1150.00' },
  { asset: SANDBOX_BTC, available: '0.00412800', pending: '0.00000000', eur_value: '247.68' },
]

export const SANDBOX_MINERS: VirtualMiner[] = [
  {
    id: 'sandbox-miner-1',
    user: 'sandbox',
    name: 'Rig Alpha',
    status: 'active',
    algorithm: 'sha256',
    reward_asset: SANDBOX_BTC,
    base_hashrate_ths: '100.000000',
    bonus_hashrate_ths: '40.000000',
    effective_hashrate_ths: '140.000000',
    effective_power_w: '4200.00',
    expires_at: new Date(Date.now() + 1000 * 60 * 60 * 24 * 47).toISOString(),
    days_remaining: 47,
    auto_renew: false,
    lifetime_gross_reward: '0.00512000',
    lifetime_electricity_cost: '41.20',
    lifetime_platform_fee: '0.00051200',
    lifetime_net_reward: '0.00412800',
    lifetime_epochs: 38,
    uptime_pct: '98.400',
    is_sandbox: true,
    sku: {
      id: 'sandbox-sku-1',
      name: 'Pro 100 TH/s',
      slug: 'pro-100',
      tier_name: 'Pro',
      description: 'Sandbox product preview.',
      marketing_summary: 'Mid-range SHA-256 contract.',
      image_url: '',
      algorithm: 'sha256',
      reward_asset: SANDBOX_BTC,
      base_hashrate_ths: '100.000000',
      base_power_w: '3000.00',
      base_efficiency_jth: '20.0000',
      rental_asset: SANDBOX_USDT,
      rental_price: '320.000000',
      billing_period: 'month',
      min_term_periods: 1,
      max_term_periods: 12,
      reward_mode: 'pro_rata_actual',
      platform_fee_bps: 1000,
      meter_electricity: true,
      total_supply: null,
      sold_count: 0,
      capacity_remaining: null,
      requires_kyc_tier: 1,
      is_featured: true,
      specs: {},
    },
    installed_modules: [
      {
        id: 'sandbox-module-1',
        quantity: 1,
        installed_at: new Date(Date.now() - 1000 * 60 * 60 * 24 * 12).toISOString(),
        status: 'installed',
        price_paid: '85.000000',
        module: {
          id: 'sandbox-hw-1',
          name: 'Cooling array Mk II',
          slug: 'cooling-mk2',
          module_type: 'cooling',
          tier_label: 'Mk II',
          description: 'Reduces thermal throttling, adding sustained hashrate.',
          hashrate_bonus_ths: '40.000000',
          efficiency_multiplier: '0.9400',
          power_draw_w_delta: '1200.00',
          price: '85.000000',
          price_asset: SANDBOX_USDT,
          max_per_miner: 1,
          requires_module: null,
          specs: {},
        },
      },
    ],
  },
]

/** Twelve days of simulated net earnings, shaped for the dashboard chart. */
export const SANDBOX_EARNINGS_SERIES: { day: string; net: number; gross: number; electricity: number }[] = Array.from(
  { length: 12 },
  (_, index) => {
    const date = new Date(Date.now() - 1000 * 60 * 60 * 24 * (11 - index))
    // Deliberately uneven: real earnings vary with difficulty and uptime, and a
    // flat line would misrepresent how mining actually behaves.
    const variance = [1, 0.94, 1.06, 0.88, 1.02, 0.97, 1.11, 0.9, 1.04, 0.86, 1.08, 0.99][index] ?? 1
    const gross = Number((0.000142 * variance).toFixed(8))
    const electricity = Number((0.000021 * variance).toFixed(8))
    return {
      day: date.toISOString().slice(0, 10),
      gross,
      electricity,
      net: Number((gross - electricity - gross * 0.1).toFixed(8)),
    }
  },
)

export const SANDBOX_DEPOSITS: Deposit[] = [
  {
    id: 'sandbox-deposit-1',
    asset: SANDBOX_USDT,
    tx_hash: '0x' + 'a1'.repeat(32),
    amount: '1250.000000',
    confirmations: 19,
    confirmations_required: 19,
    status: 'credited',
    first_seen_at: new Date(Date.now() - 1000 * 60 * 60 * 24 * 5).toISOString(),
    credited_at: new Date(Date.now() - 1000 * 60 * 60 * 24 * 5 + 1000 * 60 * 4).toISOString(),
    explorer_url: '',
    is_sandbox: true,
  },
]

export const SANDBOX_LEDGER: LedgerLine[] = [
  {
    id: 'sandbox-line-1',
    entry_type: 'mining_reward',
    description: 'Mining reward - epoch 2026-12-09',
    asset: SANDBOX_BTC,
    amount: '0.00012700',
    eur_value: '7.62',
    posted_at: new Date(Date.now() - 1000 * 60 * 60 * 9).toISOString(),
    status: 'posted',
  },
  {
    id: 'sandbox-line-2',
    entry_type: 'electricity_cost',
    description: 'Electricity allocation - epoch 2026-12-09',
    asset: SANDBOX_USDT,
    amount: '-1.260000',
    eur_value: '-1.16',
    posted_at: new Date(Date.now() - 1000 * 60 * 60 * 9).toISOString(),
    status: 'posted',
  },
  {
    id: 'sandbox-line-3',
    entry_type: 'hardware_purchase',
    description: 'Upgrade - Cooling array Mk II',
    asset: SANDBOX_USDT,
    amount: '-85.000000',
    eur_value: '-78.20',
    posted_at: new Date(Date.now() - 1000 * 60 * 60 * 24 * 12).toISOString(),
    status: 'posted',
  },
  {
    id: 'sandbox-line-4',
    entry_type: 'rental_fee',
    description: 'Miner rental - Pro 100 TH/s (1 month)',
    asset: SANDBOX_USDT,
    amount: '-320.000000',
    eur_value: '-294.40',
    posted_at: new Date(Date.now() - 1000 * 60 * 60 * 24 * 38).toISOString(),
    status: 'posted',
  },
  {
    id: 'sandbox-line-5',
    entry_type: 'sandbox_grant',
    description: 'Sandbox demo funds granted',
    asset: SANDBOX_USDT,
    amount: '1250.000000',
    eur_value: '1150.00',
    posted_at: new Date(Date.now() - 1000 * 60 * 60 * 24 * 40).toISOString(),
    status: 'posted',
  },
]
