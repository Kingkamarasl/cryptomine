/**
 * Checkout: configure a rental contract, create the order and pay it from the
 * wallet balance.
 *
 * The order is the durable record: the backend snapshots prices at creation, so
 * the summary shown after `POST /orders/` is exactly what was agreed. Payment
 * posts a balanced ledger entry; nothing here moves money outside that path.
 *
 * Creation is idempotent on an `Idempotency-Key` derived from the current
 * intent (SKU, term, quantity, promotion, attempt), so a double-click or a
 * retry after a network error cannot create a second order or charge twice.
 */
import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { IconArrowLeft, IconBolt, IconCheck } from '../components/icons'
import { Alert, Badge, Button, Card, CardHeader, KeyValue, SectionHeading, Steps } from '../components/ui'
import { ApiError, api } from '../lib/api'
import { formatCrypto, formatHashrate } from '../lib/format'
import { isUuid } from '../lib/ids'
import { ordersApi, type Order, type Promotion } from '../lib/orders'
import type { Balance } from '../lib/types'
import { selectKycTier, useAuthStore } from '../stores/auth'

interface CheckoutSku {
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
  rental_asset: string
  reward_asset: string
  billing_period: string
  min_term_periods: number
  max_term_periods: number
  requires_kyc_tier: number
  capacity_remaining: number | null
  total_supply: number | null
  platform_fee_bps: number
  hardware_class: 'asic' | 'gpu' | 'cpu'
  reference_hardware: string
}

function asNumber(value: string | number | null | undefined): number {
  const parsed = typeof value === 'number' ? value : Number.parseFloat(value ?? '')
  return Number.isFinite(parsed) ? parsed : 0
}

/** Mirrors the backend's `_discount_for`: percentage with an optional cap. */
function estimateDiscount(promotion: Promotion | null, amount: number): number {
  if (!promotion) return 0
  let discount =
    promotion.discount_type === 'percentage'
      ? (amount * asNumber(promotion.discount_value)) / 100
      : asNumber(promotion.discount_value)
  const cap = asNumber(promotion.max_discount_amount)
  if (promotion.discount_type === 'percentage' && cap > 0 && discount > cap) discount = cap
  return Math.max(0, Math.min(discount, amount))
}

function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return fallback
}

export function CheckoutPage() {
  const { skuUuid } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const tier = useAuthStore(selectKycTier)
  const validParam = isUuid(skuUuid)

  const skuQuery = useQuery({
    queryKey: ['real-sku', skuUuid],
    queryFn: async () => {
      const skus = await api.get<CheckoutSku[]>('/miners/skus/')
      const match = skus.find((entry) => entry.id === skuUuid)
      if (!match) throw new Error('That plan is not in the catalogue.')
      return match
    },
    enabled: validParam,
  })
  const balancesQuery = useQuery({
    queryKey: ['ledger-balances'],
    queryFn: () => api.get<Balance[]>('/ledger/balances/'),
    enabled: !sandboxActive,
  })

  const sku = skuQuery.data
  const [term, setTerm] = useState(1)
  const [quantity, setQuantity] = useState(1)
  const [promoCode, setPromoCode] = useState('')
  const [promotion, setPromotion] = useState<Promotion | null>(null)
  const [promoBusy, setPromoBusy] = useState(false)
  const [promoError, setPromoError] = useState<string | null>(null)
  const [order, setOrder] = useState<Order | null>(null)
  const [paidOrder, setPaidOrder] = useState<Order | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)

  const effectiveTerm = sku ? Math.min(Math.max(term, sku.min_term_periods), sku.max_term_periods) : 1
  const unitPrice = asNumber(sku?.rental_price)
  const subtotal = unitPrice * effectiveTerm * quantity
  const discount = estimateDiscount(promotion, subtotal)
  const total = Math.max(0, subtotal - discount)

  // One key per intent: retries and double-clicks replay the same order, while
  // changing term/quantity/promotion or cancelling starts a fresh one.
  const idempotencyKey = useMemo(
    () => crypto.randomUUID(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [sku?.id, effectiveTerm, quantity, promotion?.code, attempt],
  )

  const payAsset = order?.pay_asset ?? null
  const balance = payAsset ? balancesQuery.data?.find((entry) => entry.asset.slug === payAsset.slug) : undefined
  // Unknown balance is treated as not covering: the payment would fail with an
  // insufficient-balance error, so warn before the user tries.
  const balanceCovers = !order || (balance ? asNumber(balance.available) >= asNumber(order.total_amount) : false)

  if (sandboxActive) {
    return (
      <div className="space-y-4">
        <SectionHeading title="Checkout" />
        <Alert tone="warning">Explore mode has no real balance, so there is nothing to rent. Register to place an order.</Alert>
        <Link to="/register" className="btn btn-primary">Create an account</Link>
      </div>
    )
  }
  if (skuQuery.isLoading) return <Card><p className="text-sm text-text-secondary">Loading contract…</p></Card>
  if (!sku) {
    return (
      <div className="space-y-4">
        <SectionHeading title="Contract not found" />
        <Alert tone="warning">{errorMessage(skuQuery.error, 'That plan is not in the catalogue.')}</Alert>
        <Button variant="secondary" onClick={() => navigate('/marketplace')} icon={<IconArrowLeft />}>Back to marketplace</Button>
      </div>
    )
  }
  if (tier < sku.requires_kyc_tier) {
    return (
      <div className="space-y-4">
        <SectionHeading title={`Rent ${sku.name}`} />
        <Alert tone="warning" title={`Verification required (tier ${sku.requires_kyc_tier})`}>
          Your account is at tier {tier}. Identity verification unlocks renting this contract.
        </Alert>
        <div className="flex gap-2">
          <Link to="/verify" className="btn btn-primary">Start verification</Link>
          <Link to={`/marketplace/${sku.id}`} className="btn btn-secondary">Back to details</Link>
        </div>
      </div>
    )
  }

  async function applyPromotion() {
    if (!sku || !promoCode.trim()) return
    setPromoBusy(true)
    setPromoError(null)
    try {
      const validated = await ordersApi.validatePromotion({
        code: promoCode.trim(),
        order_type: 'rental',
        sku: sku.slug,
        amount: subtotal.toFixed(8),
      })
      setPromotion(validated)
    } catch (err) {
      setPromotion(null)
      setPromoError(errorMessage(err, 'That promotion code is not valid for this order.'))
    } finally {
      setPromoBusy(false)
    }
  }

  async function confirm() {
    if (!sku) return
    setBusy(true)
    setError(null)
    try {
      let current = order
      if (!current) {
        current = await ordersApi.create(
          {
            order_type: 'rental',
            sku: sku.slug,
            term_periods: effectiveTerm,
            quantity,
            promotion_code: promotion?.code ?? '',
          },
          idempotencyKey,
        )
        setOrder(current)
      }
      await ordersApi.pay(current.id)
      const fresh = await ordersApi.get(current.id)
      setPaidOrder(fresh)
      setOrder(fresh)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['my-miners'] }),
        queryClient.invalidateQueries({ queryKey: ['ledger-balances'] }),
        queryClient.invalidateQueries({ queryKey: ['ledger-statement'] }),
        queryClient.invalidateQueries({ queryKey: ['orders'] }),
      ])
    } catch (err) {
      setError(errorMessage(err, 'Could not complete the order.'))
    } finally {
      setBusy(false)
    }
  }

  async function cancelPending() {
    if (!order) return
    setBusy(true)
    setError(null)
    try {
      await ordersApi.cancel(order.id, 'customer_cancelled_checkout')
      setOrder(null)
      setPaidOrder(null)
      setAttempt((value) => value + 1)
    } catch (err) {
      setError(errorMessage(err, 'Could not cancel the order.'))
    } finally {
      setBusy(false)
    }
  }

  const step = paidOrder ? 2 : order ? 1 : 0

  return (
    <div className="space-y-6">
      <Link to={`/marketplace/${sku.id}`} className="btn btn-ghost !px-0 text-text-secondary"><IconArrowLeft className="text-lg" /> {sku.name}</Link>
      <SectionHeading title="Checkout"><Badge tone="info">{sku.hardware_class.toUpperCase()}</Badge></SectionHeading>
      <Steps steps={['Configure', 'Pay', 'Confirmed']} current={step} />

      {paidOrder ? (
        <Card>
          <CardHeader title="Order paid" subtitle={`Order ${paidOrder.order_number}`} />
          <dl>
            <KeyValue label="Status"><Badge tone="success">{paidOrder.status}</Badge></KeyValue>
            <KeyValue label="Total paid">{formatCrypto(paidOrder.total_amount, paidOrder.pay_asset)}</KeyValue>
            <KeyValue label="Contract">{sku.name} × {paidOrder.quantity}</KeyValue>
            <KeyValue label="Term">{paidOrder.term_periods} {sku.billing_period}(s)</KeyValue>
          </dl>
          <p className="mt-4 text-sm text-text-secondary">
            Payment is posted to your ledger. Your miner appears under My miners as soon as the order is fulfilled.
          </p>
          <div className="mt-5 flex flex-wrap gap-2">
            <Button onClick={() => navigate('/miners')}>View my miners</Button>
            <Button variant="secondary" onClick={() => navigate('/marketplace')}>Rent another</Button>
          </div>
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="space-y-6 lg:col-span-2">
            <Card>
              <CardHeader title="Configure the contract" subtitle="Prices are locked when the order is created" icon={<IconBolt />} />
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label htmlFor="checkout-term" className="mb-1.5 block text-sm font-medium text-text-secondary">Term ({sku.billing_period}s)</label>
                  <select id="checkout-term" className="input" value={effectiveTerm} onChange={(event) => { setTerm(Number(event.target.value)); setOrder(null); setPaidOrder(null) }} disabled={Boolean(order)}>
                    {Array.from({ length: sku.max_term_periods - sku.min_term_periods + 1 }, (_, index) => sku.min_term_periods + index).map((periods) => (
                      <option key={periods} value={periods}>{periods} {sku.billing_period}{periods === 1 ? '' : 's'}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="checkout-quantity" className="mb-1.5 block text-sm font-medium text-text-secondary">Quantity</label>
                  <input id="checkout-quantity" className="input tabular" type="number" min={1} max={sku.capacity_remaining ?? undefined} value={quantity} onChange={(event) => { setQuantity(Math.max(1, Number(event.target.value) || 1)); setOrder(null); setPaidOrder(null) }} disabled={Boolean(order)} />
                </div>
              </div>
              <div className="mt-4">
                <label htmlFor="checkout-promo" className="mb-1.5 block text-sm font-medium text-text-secondary">Promotion code (optional)</label>
                <div className="flex gap-2">
                  <input id="checkout-promo" className="input font-mono uppercase" value={promoCode} onChange={(event) => { setPromoCode(event.target.value.toUpperCase()); setPromoError(null) }} placeholder="CODE" disabled={Boolean(order)} />
                  <Button type="button" variant="secondary" onClick={() => void applyPromotion()} loading={promoBusy} disabled={!promoCode.trim() || Boolean(order)}>Apply</Button>
                </div>
                {promoError ? <p className="mt-2 text-sm text-danger-400">{promoError}</p> : null}
                {promotion ? <p className="mt-2 text-sm text-success-400"><IconCheck className="inline" /> {promotion.name || promotion.code} applied</p> : null}
              </div>
            </Card>

            {order ? (
              <Card>
                <CardHeader title="Order created" subtitle={`Order ${order.order_number} · awaiting payment`} />
                <dl>
                  <KeyValue label="Subtotal">{formatCrypto(order.subtotal, order.pay_asset)}</KeyValue>
                  <KeyValue label="Discount">{formatCrypto(order.discount_amount, order.pay_asset)}</KeyValue>
                  <KeyValue label="Total">{formatCrypto(order.total_amount, order.pay_asset)}</KeyValue>
                  <KeyValue label="Available balance">{balance ? formatCrypto(balance.available, balance.asset) : 'No balance for this asset'}</KeyValue>
                  <KeyValue label="Expires">{new Date(order.expires_at).toLocaleString()}</KeyValue>
                </dl>
                {!balanceCovers ? (
                  <Alert tone="warning" title="Insufficient balance">
                    Deposit {order.pay_asset?.symbol ?? 'funds'} first, then pay this order. <Link to="/wallet" className="underline">Go to wallet</Link>
                  </Alert>
                ) : null}
              </Card>
            ) : null}

            {error ? <Alert tone="danger" title="Checkout failed">{error}</Alert> : null}
          </div>

          <div className="space-y-6">
            <Card>
              <CardHeader title="Summary" />
              <dl>
                <KeyValue label="Contract">{sku.name}</KeyValue>
                <KeyValue label="Virtual capacity">{formatHashrate(sku.base_hashrate_ths)}</KeyValue>
                <KeyValue label="Unit price">{sku.rental_price} {sku.rental_asset} / {sku.billing_period}</KeyValue>
                <KeyValue label="Term">{effectiveTerm} {sku.billing_period}(s)</KeyValue>
                <KeyValue label="Quantity">{quantity}</KeyValue>
                <KeyValue label="Subtotal">{formatCrypto(subtotal.toFixed(8), { symbol: sku.rental_asset, decimals: 8 })}</KeyValue>
                {promotion ? <KeyValue label={`Discount (${promotion.code})`}>−{formatCrypto(discount.toFixed(8), { symbol: sku.rental_asset, decimals: 8 })}</KeyValue> : null}
                <KeyValue label="Total">{formatCrypto(total.toFixed(8), { symbol: sku.rental_asset, decimals: 8 })}</KeyValue>
              </dl>
              <Button className="mt-5 w-full" onClick={() => void confirm()} loading={busy} disabled={Boolean(order) && !order?.is_payable}>
                {order ? 'Pay now' : 'Create order and pay'}
              </Button>
              {order ? <Button className="mt-2 w-full" variant="secondary" onClick={() => void cancelPending()} disabled={busy}>Cancel order</Button> : null}
              <p className="mt-3 text-xs leading-relaxed text-text-muted">
                The estimate above is final once the order is created: the backend snapshots the agreed prices. Payment is taken from your wallet balance.
              </p>
            </Card>
            <Card>
              <CardHeader title="What you are buying" />
              <p className="text-sm leading-relaxed text-text-secondary">{sku.marketing_summary || sku.description}</p>
              <p className="mt-3 text-xs leading-relaxed text-text-muted">
                Earnings are a variable pro-rata share of realised fleet output after costs, not a promised rate.
              </p>
            </Card>
          </div>
        </div>
      )}
    </div>
  )
}
