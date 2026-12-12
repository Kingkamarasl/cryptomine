/**
 * Earnings calculator built only from realised projections.
 *
 * The projection is the single forward-looking input, and it carries the
 * realised epoch window it was computed from. This component scales that
 * observed rate by hashrate (and, for a modelled contract, by planned uptime)
 * on the client. When a SKU has no projection there is no fallback estimate:
 * the UI says so and shows no yield.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { IconArrowRight, IconBolt, IconCalculator, IconChart, IconChip } from './icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  KeyValue,
  StatCard,
  type Tone,
} from './ui'
import { accrualApi, type RewardProjection } from '../lib/accrual'
import { api, ApiError } from '../lib/api'
import { formatCrypto, formatDate, formatFiat, formatHashrate, formatPercent } from '../lib/format'
import { hardwareProfile } from '../lib/hardware'
import { useAuthStore } from '../stores/auth'

const DAYS_PER_MONTH = 30
const QUANTITY_MIN = 1
const QUANTITY_MAX = 100
const TERM_MIN = 1
const TERM_MAX = 12
const UPTIME_MIN = 50
const UPTIME_MAX = 100
const UPTIME_DEFAULT = 99

interface CalculatorMiner {
  id: string
  name: string
  sku: string
  sku_name: string
  sku_hardware_class?: string
  sku_reference_hardware?: string
  status: string
  algorithm: string
  reward_asset: string
  effective_hashrate_ths: string
  days_remaining?: number | null
  is_sandbox?: boolean
}

interface CalculatorSku {
  id: string
  name: string
  slug: string
  hardware_class: string
  reference_hardware?: string
  algorithm: string
  reward_asset: string
  rental_asset: string
  base_hashrate_ths: string
  base_power_w: string
  rental_price: string
  billing_period: string
}

interface ScaledEstimate {
  factor: number
  dailyGross: number
  dailyElectricityEur: number
  dailyPlatformFee: number
  dailyNet: number
  dailyNetEur: number
  minDailyNet: number
  maxDailyNet: number
}

interface DeviceRow {
  miner: CalculatorMiner
  projection?: RewardProjection
  estimate?: ScaledEstimate
}

interface FleetTotal {
  asset: { symbol: string; decimals: number }
  devices: number
  dailyNet: number
  dailyNetEur: number
  minDailyNet: number
  maxDailyNet: number
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function numeric(value: string, fallback: number): number {
  const parsed = Number.parseFloat(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function latestProjections(projections: RewardProjection[]): Map<string, RewardProjection> {
  const bySlug = new Map<string, RewardProjection>()
  for (const projection of projections) {
    const existing = bySlug.get(projection.sku.slug)
    if (!existing || new Date(projection.computed_at).getTime() > new Date(existing.computed_at).getTime()) {
      bySlug.set(projection.sku.slug, projection)
    }
  }
  return bySlug
}

function scaleProjection(
  projection: RewardProjection,
  hashrateRatio: number,
  uptimePct = 100,
): ScaledEstimate {
  const factor = hashrateRatio * (uptimePct / 100)
  const times = (value: string) => Number.parseFloat(value) * factor
  return {
    factor,
    dailyGross: times(projection.projected_daily_gross),
    dailyElectricityEur: times(projection.projected_daily_electricity),
    dailyPlatformFee: times(projection.projected_daily_platform_fee),
    dailyNet: times(projection.projected_daily_net),
    dailyNetEur: times(projection.projected_daily_net_eur),
    minDailyNet: times(projection.min_daily_net),
    maxDailyNet: times(projection.max_daily_net),
  }
}

function projectionAsset(projection: RewardProjection): { symbol: string; decimals: number } {
  return { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 }
}

function confidenceTone(confidence: string): Tone {
  if (confidence === 'high') return 'success'
  if (confidence === 'medium') return 'info'
  return 'warning'
}

function readableError(error: unknown): string {
  if (error instanceof ApiError && error.status === 401) {
    return 'Your session is no longer valid. Sign in again to load rented devices.'
  }
  return String(error)
}

export function EarningsCalculator() {
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const realSession = useAuthStore(
    (state) => state.mode === 'user' && Boolean(state.user) && !state.sandboxActive,
  )
  const [tab, setTab] = useState<'devices' | 'contract'>('devices')

  const projectionsQuery = useQuery({
    queryKey: ['calculator-projections'],
    queryFn: () => accrualApi.projections(undefined, 200),
  })
  const skusQuery = useQuery({
    queryKey: ['real-skus'],
    queryFn: () => api.get<CalculatorSku[]>('/miners/skus/'),
  })
  const minersQuery = useQuery({
    queryKey: ['my-miners'],
    queryFn: () => api.get<CalculatorMiner[]>('/miners/mine/'),
    enabled: realSession,
  })

  const projections = projectionsQuery.data?.results ?? []
  const skus = skusQuery.data ?? []
  const miners = minersQuery.data ?? []
  const bySlug = latestProjections(projections)
  const activeTab = realSession ? tab : 'contract'

  return (
    <div className="space-y-6">
      {realSession ? (
        <div role="tablist" aria-label="Calculator mode" className="flex flex-wrap gap-2">
          <Button
            role="tab"
            id="calculator-tab-devices"
            aria-controls="calculator-panel-devices"
            aria-selected={activeTab === 'devices'}
            variant={activeTab === 'devices' ? 'primary' : 'secondary'}
            icon={<IconBolt />}
            onClick={() => setTab('devices')}
          >
            My rented devices
          </Button>
          <Button
            role="tab"
            id="calculator-tab-contract"
            aria-controls="calculator-panel-contract"
            aria-selected={activeTab === 'contract'}
            variant={activeTab === 'contract' ? 'primary' : 'secondary'}
            icon={<IconChip />}
            onClick={() => setTab('contract')}
          >
            Model a contract
          </Button>
        </div>
      ) : (
        <Alert
          tone="info"
          title={sandboxActive ? 'Explore mode has no rented devices' : 'Sign in to see your rented devices'}
        >
          {sandboxActive
            ? 'Explore sessions have no authenticated customer record, so there are no personal contracts or earnings to show. '
            : 'Rented-device estimates need a signed-in customer session. '}
          The contract calculator below uses only public projections computed from realised epochs. No simulated
          earnings are used.
        </Alert>
      )}

      {activeTab === 'devices' && realSession ? (
        <div role="tabpanel" id="calculator-panel-devices" aria-labelledby="calculator-tab-devices">
          <RentedDevicesPanel
            miners={miners}
            bySlug={bySlug}
            isLoading={minersQuery.isLoading || projectionsQuery.isLoading}
            error={minersQuery.error || projectionsQuery.error}
          />
        </div>
      ) : (
        <div role="tabpanel" id="calculator-panel-contract" aria-labelledby={realSession ? 'calculator-tab-contract' : undefined}>
          <ContractCalculator
            skus={skus}
            bySlug={bySlug}
            isLoading={skusQuery.isLoading || projectionsQuery.isLoading}
            error={skusQuery.error || projectionsQuery.error}
          />
        </div>
      )}

      <EstimateDisclosure />
    </div>
  )
}

function RentedDevicesPanel({
  miners,
  bySlug,
  isLoading,
  error,
}: {
  miners: CalculatorMiner[]
  bySlug: Map<string, RewardProjection>
  isLoading: boolean
  error: unknown
}) {
  if (isLoading) {
    return (
      <Card>
        <p className="text-sm text-text-secondary">Loading your rented devices and their realised projections…</p>
      </Card>
    )
  }

  if (error) {
    return (
      <Alert tone="danger" title="Could not load your rented devices">
        {readableError(error)}
      </Alert>
    )
  }

  if (miners.length === 0) {
    return (
      <EmptyState
        title="No rented devices yet"
        icon={<IconBolt />}
        action={
          <Link to="/marketplace" className="btn btn-primary">
            Browse the marketplace <IconArrowRight />
          </Link>
        }
      >
        Rented contracts appear here with a projection once they have settled epochs behind them.
      </EmptyState>
    )
  }

  const rows: DeviceRow[] = miners.map((miner) => {
    const projection = bySlug.get(miner.sku)
    const projectedHashrate = projection ? Number.parseFloat(projection.hashrate_ths) : 0
    const effectiveHashrate = Number.parseFloat(miner.effective_hashrate_ths)
    const ratio = projectedHashrate > 0 && effectiveHashrate > 0 ? effectiveHashrate / projectedHashrate : 0
    return {
      miner,
      projection,
      estimate: projection && ratio > 0 ? scaleProjection(projection, ratio) : undefined,
    }
  })

  const withProjection = rows.filter((row) => row.estimate && row.projection).length
  const totals = buildFleetTotals(rows)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-text-primary">My rented devices</h2>
          <p className="mt-0.5 text-sm text-text-secondary">
            Scaled to each contract&apos;s effective hashrate from its SKU&apos;s latest realised projection.
          </p>
        </div>
        <Badge tone={withProjection > 0 ? 'success' : 'warning'}>
          {withProjection} of {rows.length} with projections
        </Badge>
      </div>

      {withProjection === 0 ? (
        <Alert tone="warning" title="No fleet total is shown">
          No rented device has a realised projection yet. Nothing is estimated in its place.
        </Alert>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {totals.map((total) => (
            <StatCard
              key={`${total.asset.symbol}-daily`}
              label={`Fleet net / day · ${total.asset.symbol}`}
              value={formatCrypto(total.dailyNet, total.asset)}
              sub={`${formatFiat(total.dailyNetEur)} · ${total.devices} device${total.devices === 1 ? '' : 's'} with projections`}
              icon={<IconChart />}
              tone="success"
            />
          ))}
          {totals.map((total) => (
            <StatCard
              key={`${total.asset.symbol}-month`}
              label={`30-day net · ${total.asset.symbol}`}
              value={formatCrypto(total.dailyNet * DAYS_PER_MONTH, total.asset)}
              sub={formatFiat(total.dailyNetEur * DAYS_PER_MONTH)}
            />
          ))}
          {totals.map((total) => (
            <StatCard
              key={`${total.asset.symbol}-range`}
              label={`Observed fleet range / day · ${total.asset.symbol}`}
              value={
                <span className="text-base">
                  {formatCrypto(total.minDailyNet, total.asset)} – {formatCrypto(total.maxDailyNet, total.asset)}
                </span>
              }
              sub="Worst to best realised epoch, scaled by effective hashrate"
              icon={<IconBolt />}
              tone="info"
            />
          ))}
        </div>
      )}

      <ul className="grid gap-4 xl:grid-cols-2">
        {rows.map(({ miner, projection, estimate }) => {
          const profile = hardwareProfile(miner.sku_hardware_class)
          const remaining = miner.days_remaining
          return (
            <Card as="li" key={miner.id} className="flex flex-col">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="truncate text-base font-semibold text-text-primary">
                      {miner.name || miner.sku_name}
                    </h3>
                    <Badge tone="info">{profile.label}</Badge>
                  </div>
                  <p className="mt-0.5 text-xs text-text-muted">
                    {miner.sku_name} · {miner.algorithm} · rewards in {miner.reward_asset}
                  </p>
                  {miner.sku_reference_hardware ? (
                    <p className="mt-1 text-xs text-text-secondary">Modelled on {miner.sku_reference_hardware}</p>
                  ) : null}
                </div>
                <Badge tone={miner.status === 'active' ? 'success' : 'neutral'}>{miner.status}</Badge>
              </div>

              <dl className="mt-4 grid grid-cols-2 gap-3 border-y border-border-subtle py-4 sm:grid-cols-4">
                <div>
                  <dt className="text-xs text-text-muted">Hardware class</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-text-primary">{profile.label}</dd>
                </div>
                <div>
                  <dt className="text-xs text-text-muted">Reference model</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-text-primary">
                    {miner.sku_reference_hardware || 'Not published'}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-text-muted">Effective hashrate</dt>
                  <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">
                    {formatHashrate(miner.effective_hashrate_ths)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-text-muted">Remaining</dt>
                  <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">
                    {remaining == null ? 'No fixed expiry' : `${remaining} day${remaining === 1 ? '' : 's'}`}
                  </dd>
                </div>
              </dl>

              {projection && estimate ? (
                <div className="mt-4 rounded-lg border border-border-subtle bg-surface-2/50 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Projected net</p>
                    <div className="flex flex-wrap gap-2">
                      <Badge tone={confidenceTone(projection.confidence)}>{projection.confidence} confidence</Badge>
                      {projection.is_stale ? <Badge tone="warning">Stale</Badge> : null}
                    </div>
                  </div>

                  <div className="mt-3 grid gap-4 sm:grid-cols-2">
                    <div>
                      <p className="tabular text-2xl font-semibold text-text-primary">
                        {formatCrypto(estimate.dailyNet, projectionAsset(projection))}{' '}
                        <span className="text-xs font-normal text-text-muted">/ day</span>
                      </p>
                      <p className="tabular mt-1 text-xs text-text-secondary">≈ {formatFiat(estimate.dailyNetEur)}</p>
                    </div>
                    <div>
                      <p className="text-xs font-medium tracking-wide text-text-muted uppercase">30-day net</p>
                      <p className="tabular mt-1 text-base font-semibold text-text-primary">
                        {formatCrypto(estimate.dailyNet * DAYS_PER_MONTH, projectionAsset(projection))}
                      </p>
                      <p className="tabular mt-0.5 text-xs text-text-secondary">
                        ≈ {formatFiat(estimate.dailyNetEur * DAYS_PER_MONTH)}
                      </p>
                    </div>
                  </div>

                  <div className="mt-3 border-t border-border-subtle pt-3">
                    <p className="text-xs text-text-muted">
                      Observed range per day · {projection.based_on_epochs} epochs
                    </p>
                    <p className="tabular mt-1 font-mono text-xs text-text-secondary">
                      {formatCrypto(estimate.minDailyNet, projectionAsset(projection))} –{' '}
                      {formatCrypto(estimate.maxDailyNet, projectionAsset(projection))}
                    </p>
                    <p className="mt-1 text-xs text-text-muted">
                      Scaled from {formatHashrate(projection.hashrate_ths)} projected to{' '}
                      {formatHashrate(miner.effective_hashrate_ths)} effective.
                    </p>
                  </div>

                  {projection.is_stale ? (
                    <p className="mt-2 text-xs leading-relaxed text-warn-400">
                      This projection is stale: the realised window behind it is older than the freshness threshold.
                    </p>
                  ) : null}
                  {typeof projection.assumptions?.note === 'string' ? (
                    <p className="mt-2 text-xs leading-relaxed text-text-muted">{projection.assumptions.note}</p>
                  ) : null}
                </div>
              ) : (
                <div className="mt-4 rounded-lg border border-dashed border-border-subtle p-4">
                  <p className="text-sm font-semibold text-text-primary">No realised projection yet</p>
                  <p className="mt-1 text-xs leading-relaxed text-text-secondary">
                    No estimate is substituted. Figures appear after a projection has been computed from settled
                    epochs for this SKU.
                  </p>
                </div>
              )}
            </Card>
          )
        })}
      </ul>
    </div>
  )
}

function buildFleetTotals(rows: DeviceRow[]): FleetTotal[] {
  const totals = new Map<string, FleetTotal>()
  for (const { projection, estimate } of rows) {
    if (!projection || !estimate) continue
    const key = projection.asset.symbol
    const total = totals.get(key) ?? {
      asset: projectionAsset(projection),
      devices: 0,
      dailyNet: 0,
      dailyNetEur: 0,
      minDailyNet: 0,
      maxDailyNet: 0,
    }
    total.devices += 1
    total.dailyNet += estimate.dailyNet
    total.dailyNetEur += estimate.dailyNetEur
    total.minDailyNet += estimate.minDailyNet
    total.maxDailyNet += estimate.maxDailyNet
    totals.set(key, total)
  }
  return [...totals.values()]
}

function ContractCalculator({
  skus,
  bySlug,
  isLoading,
  error,
}: {
  skus: CalculatorSku[]
  bySlug: Map<string, RewardProjection>
  isLoading: boolean
  error: unknown
}) {
  const [selectedSkuId, setSelectedSkuId] = useState('')
  const [quantity, setQuantity] = useState('1')
  const [term, setTerm] = useState(1)
  const [uptime, setUptime] = useState(String(UPTIME_DEFAULT))

  if (isLoading) {
    return (
      <Card>
        <p className="text-sm text-text-secondary">Loading the contract catalogue and realised projections…</p>
      </Card>
    )
  }

  if (error) {
    return (
      <Alert tone="danger" title="Could not load the catalogue or projections">
        {String(error)}
      </Alert>
    )
  }

  if (skus.length === 0) {
    return (
      <Card>
        <p className="text-sm text-text-secondary">No active contracts are currently listed. No estimate is shown.</p>
      </Card>
    )
  }

  const selectedSku =
    skus.find((sku) => sku.id === selectedSkuId) ??
    skus.find((sku) => bySlug.has(sku.slug)) ??
    skus[0]
  const projection = bySlug.get(selectedSku.slug)
  const quantityValue = clamp(numeric(quantity, QUANTITY_MIN), QUANTITY_MIN, QUANTITY_MAX)
  const uptimeValue = clamp(numeric(uptime, UPTIME_DEFAULT), UPTIME_MIN, UPTIME_MAX)
  const termValue = clamp(term, TERM_MIN, TERM_MAX)
  const baseHashrate = numeric(selectedSku.base_hashrate_ths, 0)
  const contractedHashrate = baseHashrate * quantityValue
  const projectedHashrate = projection ? numeric(projection.hashrate_ths, 0) : 0
  const ratio = projectedHashrate > 0 && contractedHashrate > 0 ? contractedHashrate / projectedHashrate : 0
  const estimate = projection && ratio > 0 ? scaleProjection(projection, ratio, uptimeValue) : undefined
  const plannedHashrate = contractedHashrate * (uptimeValue / 100)
  const termDays = termValue * DAYS_PER_MONTH

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title="Model a contract"
          subtitle="Scale a public realised projection by quantity and planned uptime"
          icon={<IconCalculator />}
        />
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <div>
            <label htmlFor="calculator-sku" className="text-sm font-medium text-text-secondary">
              Contract
            </label>
            <select
              id="calculator-sku"
              className="input mt-1.5"
              value={selectedSku.id}
              onChange={(event) => setSelectedSkuId(event.target.value)}
            >
              {skus.map((sku) => (
                <option key={sku.id} value={sku.id}>
                  {sku.name} · {formatHashrate(sku.base_hashrate_ths)}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-text-muted">
              {selectedSku.hardware_class.toUpperCase()} · {selectedSku.algorithm}
              {selectedSku.reference_hardware ? ` · ${selectedSku.reference_hardware}` : ''}
            </p>
          </div>

          <div>
            <label htmlFor="calculator-quantity" className="text-sm font-medium text-text-secondary">
              Quantity (1–100)
            </label>
            <input
              id="calculator-quantity"
              type="number"
              min={QUANTITY_MIN}
              max={QUANTITY_MAX}
              step={1}
              className="input mt-1.5"
              value={quantity}
              onChange={(event) => setQuantity(event.target.value)}
              aria-describedby="calculator-quantity-help"
            />
            <p id="calculator-quantity-help" className="mt-1 text-xs text-text-muted">
              Number of identical contracts.
            </p>
          </div>

          <div>
            <label htmlFor="calculator-term" className="text-sm font-medium text-text-secondary">
              Term (months)
            </label>
            <select
              id="calculator-term"
              className="input mt-1.5"
              value={termValue}
              onChange={(event) => setTerm(Number(event.target.value))}
            >
              {Array.from({ length: TERM_MAX - TERM_MIN + 1 }, (_, index) => TERM_MIN + index).map((months) => (
                <option key={months} value={months}>
                  {months} month{months === 1 ? '' : 's'}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-text-muted">Term totals use 30-day months.</p>
          </div>

          <div>
            <label htmlFor="calculator-uptime" className="text-sm font-medium text-text-secondary">
              Planned uptime (%)
            </label>
            <input
              id="calculator-uptime"
              type="number"
              min={UPTIME_MIN}
              max={UPTIME_MAX}
              step={0.1}
              className="input mt-1.5"
              value={uptime}
              onChange={(event) => setUptime(event.target.value)}
              aria-describedby="calculator-uptime-help"
            />
            <p id="calculator-uptime-help" className="mt-1 text-xs text-text-muted">
              50–100%. Defaults to {UPTIME_DEFAULT}%.
            </p>
          </div>
        </div>
      </Card>

      {projection && estimate ? (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Projected net / day"
              value={formatCrypto(estimate.dailyNet, projectionAsset(projection))}
              sub={`≈ ${formatFiat(estimate.dailyNetEur)}`}
              icon={<IconChart />}
              tone="success"
            />
            <StatCard
              label="30-day net"
              value={formatCrypto(estimate.dailyNet * DAYS_PER_MONTH, projectionAsset(projection))}
              sub={`≈ ${formatFiat(estimate.dailyNetEur * DAYS_PER_MONTH)}`}
            />
            <StatCard
              label={`${termValue}-month term net`}
              value={formatCrypto(estimate.dailyNet * termDays, projectionAsset(projection))}
              sub={`≈ ${formatFiat(estimate.dailyNetEur * termDays)}`}
              tone="info"
            />
            <StatCard
              label="Observed range / day"
              value={
                <span className="text-base">
                  {formatCrypto(estimate.minDailyNet, projectionAsset(projection))} –{' '}
                  {formatCrypto(estimate.maxDailyNet, projectionAsset(projection))}
                </span>
              }
              sub={`${projection.based_on_epochs} settled epochs, scaled`}
            />
          </div>

          <Card>
            <CardHeader
              title="Estimate breakdown"
              subtitle={`${quantityValue} × ${selectedSku.name} · ${termValue} month${termValue === 1 ? '' : 's'} · ${formatPercent(uptimeValue, 0)} planned uptime`}
              action={<Badge tone={confidenceTone(projection.confidence)}>{projection.confidence} confidence</Badge>}
            />
            <div className="overflow-x-auto">
              <table className="w-full min-w-[36rem] text-left text-sm">
                <thead>
                  <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                    <th scope="col" className="py-2.5 pr-4 font-medium">Line</th>
                    <th scope="col" className="py-2.5 pr-4 text-right font-medium">Per day</th>
                    <th scope="col" className="py-2.5 text-right font-medium">Term ({termValue} months)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  <tr>
                    <th scope="row" className="py-3 pr-4 font-medium text-text-primary">Gross rewards</th>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-primary">
                      {formatCrypto(estimate.dailyGross, projectionAsset(projection))}
                    </td>
                    <td className="tabular py-3 text-right font-mono text-xs text-text-primary">
                      {formatCrypto(estimate.dailyGross * termDays, projectionAsset(projection))}
                    </td>
                  </tr>
                  <tr>
                    <th scope="row" className="py-3 pr-4 font-medium text-text-primary">Electricity</th>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-warn-400">
                      {formatFiat(estimate.dailyElectricityEur)}
                    </td>
                    <td className="tabular py-3 text-right font-mono text-xs text-warn-400">
                      {formatFiat(estimate.dailyElectricityEur * termDays)}
                    </td>
                  </tr>
                  <tr>
                    <th scope="row" className="py-3 pr-4 font-medium text-text-primary">Platform fee</th>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-secondary">
                      {formatCrypto(estimate.dailyPlatformFee, projectionAsset(projection))}
                    </td>
                    <td className="tabular py-3 text-right font-mono text-xs text-text-secondary">
                      {formatCrypto(estimate.dailyPlatformFee * termDays, projectionAsset(projection))}
                    </td>
                  </tr>
                  <tr>
                    <th scope="row" className="py-3 pr-4 font-medium text-text-primary">Net reward</th>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-accent-400">
                      {formatCrypto(estimate.dailyNet, projectionAsset(projection))}
                      <span className="block text-[0.7rem] text-text-muted">≈ {formatFiat(estimate.dailyNetEur)}</span>
                    </td>
                    <td className="tabular py-3 text-right font-mono text-xs text-accent-400">
                      {formatCrypto(estimate.dailyNet * termDays, projectionAsset(projection))}
                      <span className="block text-[0.7rem] text-text-muted">
                        ≈ {formatFiat(estimate.dailyNetEur * termDays)}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-text-muted">
              Contracted hashrate {formatHashrate(contractedHashrate)}; planned average after uptime{' '}
              {formatHashrate(plannedHashrate)}. Per-day figures are the projection scaled by quantity and uptime.
            </p>
          </Card>

          <Card>
            <CardHeader title="Projection basis" subtitle="What the estimate was computed from" />
            <dl>
              <KeyValue label="Based on">{projection.based_on_epochs} realised epochs</KeyValue>
              <KeyValue label="Window">
                {formatDate(projection.window_start)} – {formatDate(projection.window_end)}
              </KeyValue>
              <KeyValue label="Computed">{formatDate(projection.computed_at)}</KeyValue>
              <KeyValue label="Projection hashrate">{formatHashrate(projection.hashrate_ths)}</KeyValue>
              <KeyValue label="Planned average hashrate">{formatHashrate(plannedHashrate)}</KeyValue>
            </dl>
            {projection.is_stale ? (
              <Alert tone="warning" title="Stale projection">
                The realised window behind this projection is older than the freshness threshold. Treat it as
                historical, not current.
              </Alert>
            ) : null}
            {typeof projection.assumptions?.note === 'string' ? (
              <p className="mt-3 text-xs leading-relaxed text-text-muted">{projection.assumptions.note}</p>
            ) : null}
          </Card>
        </>
      ) : (
        <Card>
          <CardHeader
            title="Projection unavailable"
            subtitle="No realised history for this contract"
            action={<Badge tone="warning">No estimate</Badge>}
          />
          <p className="text-sm leading-relaxed text-text-secondary">
            No realised projection exists for {selectedSku.name} yet. No yield is invented or substituted; pick
            another contract or check back once settled epochs have been computed.
          </p>
        </Card>
      )}
    </div>
  )
}

function EstimateDisclosure() {
  return (
    <Card>
      <CardHeader
        title="How this estimate is calculated"
        subtitle="Client-side arithmetic over realised projection data"
        icon={<IconChart />}
      />
      <ul className="space-y-3 text-sm text-text-secondary">
        {[
          {
            label: 'Projected from realised epochs',
            body: 'Every figure starts from a labelled projection computed over settled fleet epochs. There is no advertised rate behind it.',
          },
          {
            label: 'After costs, not before',
            body: 'The projection already includes the platform fee and metered electricity deductions. The breakdown shows the same cost lines scaled to your quantity and uptime.',
          },
          {
            label: 'Linear hashrate scaling',
            body: 'Scaling assumes a linear share of hashrate. Quantity multiplies the contracted hashrate, and planned uptime multiplies the projected earning window.',
          },
          {
            label: 'Not a guaranteed yield',
            body: 'This is an estimate, not a guaranteed yield. Network difficulty, coin price, uptime and pool luck can all move the result, and a shortfall is disclosed rather than hidden.',
          },
          {
            label: 'No projection means no number',
            body: 'When a SKU has no realised projection, the calculator shows that fact instead of substituting a made-up estimate.',
          },
        ].map((item) => (
          <li key={item.label} className="flex gap-3">
            <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-accent-500" aria-hidden="true" />
            <span>
              <span className="font-medium text-text-primary">{item.label}.</span> {item.body}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  )
}
