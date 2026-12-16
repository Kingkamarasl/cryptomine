/**
 * Typed client for the customer orders API.
 *
 * An order is the durable record of what was agreed (prices are snapshotted
 * server-side at creation); payment posts a balanced ledger entry. Creation is
 * idempotent on the `Idempotency-Key` header, so a double-clicked checkout
 * button or a network retry cannot produce a duplicate charge.
 */
import { api } from './api'

export type OrderType = 'rental' | 'upgrade' | 'renewal' | 'top_up'

export interface OrderAsset {
  id: string
  slug: string
  symbol: string
  name: string
  decimals: number
}

export interface OrderLine {
  id: string
  line_type: string
  description: string
  quantity: number
  unit_price: string
  amount: string
  asset: OrderAsset | null
  ledger_account_code: string
  sequence: number
}

export interface OrderPayment {
  id: string
  method: string
  asset: OrderAsset | null
  amount: string
  eur_value: string
  status: string
  initiated_at: string | null
  settled_at: string | null
  failure_reason: string
  tx_hash: string
}

export interface Order {
  id: string
  order_number: string
  order_type: OrderType
  status: string
  is_payable: boolean
  is_terminal: boolean
  sku: string | null
  module: string | null
  miner: string | null
  term_periods: number
  quantity: number
  subtotal: string
  discount_amount: string
  total_amount: string
  pay_asset: OrderAsset | null
  eur_value: string
  promotion: string | null
  promotion_code_snapshot: string
  sku_snapshot: Record<string, unknown>
  module_snapshot: Record<string, unknown>
  terms_version: string
  terms_accepted_at: string
  expires_at: string
  paid_at: string | null
  fulfilled_at: string | null
  cancelled_at: string | null
  cancellation_reason: string
  kyc_tier_at_order: number
  requested_ip: string | null
  request_id: string
  is_sandbox: boolean
  lines: OrderLine[]
  payments: OrderPayment[]
  created_at: string
  updated_at: string
}

export interface CreateOrderPayload {
  order_type: OrderType
  sku?: string
  module?: string
  miner?: string
  term_periods?: number
  quantity?: number
  amount?: string
  asset?: string
  promotion_code?: string
}

export interface Promotion {
  id: string
  code: string
  name: string
  description: string
  discount_type: string
  discount_value: string
  max_discount_amount: string
  applies_to_order_types: string[]
  min_order_amount: string
  requires_kyc_tier: number
  valid_from: string | null
  valid_until: string | null
  max_redemptions_per_user: number | null
  status: string
  is_active: boolean
}

export interface ValidatePromotionPayload {
  code: string
  order_type: OrderType
  sku?: string
  amount: string
}

export const ordersApi = {
  list: () => api.get<{ results: Order[] }>('/orders/'),
  get: (id: string) => api.get<Order>(`/orders/${id}/`),
  create: (payload: CreateOrderPayload, idempotencyKey: string) =>
    api.post<Order>('/orders/', payload, { idempotencyKey }),
  pay: (id: string) => api.post<OrderPayment>(`/orders/${id}/pay/`, {}),
  cancel: (id: string, reason = '') => api.post<Order>(`/orders/${id}/cancel/`, { reason }),
  validatePromotion: (payload: ValidatePromotionPayload) =>
    api.post<Promotion>('/orders/promotions/validate/', payload),
}
