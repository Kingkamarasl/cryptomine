/** Marketplace: rentable contracts backed by real fleet capacity. */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'

import { HardwareShowcase } from '../components/HardwareShowcase'
import { IconBolt, IconCheck, IconServer } from '../components/icons'
import { Alert, Badge, Button, Card, ProgressBar, SectionHeading } from '../components/ui'
import { SANDBOX_PROJECTIONS, SANDBOX_SKUS } from '../lib/catalog'
import { accrualApi } from '../lib/accrual'
import { api } from '../lib/api'
import { formatCrypto, formatHashrate, formatPower, formatBps, formatFiat } from '../lib/format'
import { classifyAlgorithm, hardwareImage, hardwareProfile, type HardwareClass } from '../lib/hardware'
import type { MinerSku } from '../lib/types'
import { useAuthStore } from '../stores/auth'

export function MarketplacePage() {
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  return sandboxActive ? <SandboxMarketplace /> : <RealMarketplace />
}

interface RealSku {
  id: string
  name: string
  slug: string
  tier_name: string
  description: string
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
  is_featured: boolean
  total_supply: number | null
  sold_count: number
  capacity_remaining: number | null
  fleet_available_hashrate_ths: string
  fleet_available_units: number
  marketing_summary: string
  platform_fee_bps: number
  hardware_class: 'asic' | 'gpu' | 'cpu'
  reference_hardware: string
  image_url: string
}

function RealMarketplace() {
  const navigate = useNavigate()
  const tier = useAuthStore((state) => state.user?.kyc_tier ?? 0)
  const [hardwareFilter, setHardwareFilter] = useState<'all' | HardwareClass>('all')
  const skusQuery = useQuery({
    queryKey: ['real-skus'],
    queryFn: () => api.get<RealSku[]>('/miners/skus/'),
  })
  const projectionsQuery = useQuery({
    queryKey: ['accrual-projections', { limit: 50 }],
    queryFn: () => accrualApi.projections(undefined, 50),
  })
  const skus = skusQuery.data ?? []
  const projections = projectionsQuery.data?.results ?? []
  const counts = skus.reduce<Record<string, number>>((acc, sku) => {
    acc[sku.hardware_class] = (acc[sku.hardware_class] ?? 0) + 1
    return acc
  }, {})
  const visibleSkus = hardwareFilter === 'all' ? skus : skus.filter((sku) => sku.hardware_class === hardwareFilter)
  const filters: { id: 'all' | HardwareClass; label: string }[] = [
    { id: 'all', label: `All (${skus.length})` },
    { id: 'asic', label: `ASIC (${counts.asic ?? 0})` },
    { id: 'gpu', label: `GPU (${counts.gpu ?? 0})` },
    { id: 'cpu', label: `CPU (${counts.cpu ?? 0})` },
  ]

  return (
    <div className="space-y-6">
      <SectionHeading title="Miner marketplace"><Badge tone="success">Live catalogue</Badge></SectionHeading>
      <Alert tone="info" title="Contracts backed by our operating fleet">Availability is calculated from online, sellable physical rigs after existing reservations. Checkout rechecks and reserves capacity; earnings remain variable shares of realised fleet output after costs.</Alert>
      {skusQuery.isLoading ? <Card><p className="text-sm text-text-secondary">Loading catalogue…</p></Card> : null}
      {skusQuery.error ? <Alert tone="danger" title="Catalogue unavailable">{String(skusQuery.error)}</Alert> : null}
      {!skusQuery.isLoading && !skusQuery.error && skus.length === 0 ? <Card><p className="text-sm text-text-secondary">No active miner SKUs are currently listed.</p></Card> : null}

      <HardwareShowcase />

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-text-primary">Rentable contracts</h2>
          <p className="mt-1 text-sm text-text-secondary">Filter by the hardware class that backs each contract.</p>
        </div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Filter contracts by hardware class">
          {filters.map((item) => (
            <Button
              key={item.id}
              type="button"
              variant={hardwareFilter === item.id ? 'primary' : 'secondary'}
              className="!px-3 !py-1.5 !text-xs"
              aria-pressed={hardwareFilter === item.id}
              onClick={() => setHardwareFilter(item.id)}
            >
              {item.label}
            </Button>
          ))}
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-3">
        {visibleSkus.map((sku) => {
          const projection = projections.find((item) => item.sku.id === sku.id)
          const soldOut = sku.fleet_available_units <= 0
          const tierLocked = tier < sku.requires_kyc_tier
          const profile = hardwareProfile(sku.hardware_class)
          return (
            <Card key={sku.id} as="article" className="flex flex-col">
              <div className="relative mb-4 overflow-hidden rounded-lg border border-border-subtle bg-surface-2">
                <img
                  src={hardwareImage(sku.hardware_class, sku.image_url)}
                  alt={`${sku.name} ${sku.hardware_class.toUpperCase()} hardware`}
                  className="aspect-video w-full object-cover"
                  loading="lazy"
                />
                <div className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-2 bg-gradient-to-t from-surface-1/95 to-transparent px-3 py-2">
                  <span className="text-xs font-medium text-text-primary">{profile.tagline}</span>
                  <Badge tone="info">{sku.hardware_class.toUpperCase()}</Badge>
                </div>
              </div>
              <div className="flex items-start justify-between gap-3"><div><div className="flex flex-wrap items-center gap-2"><h2 className="text-lg font-semibold">{sku.name}</h2></div><p className="mt-0.5 text-xs text-text-muted">{sku.algorithm} · rewards in {sku.reward_asset}</p>{sku.reference_hardware ? <p className="mt-1 text-xs text-text-secondary">Modelled on {sku.reference_hardware}</p> : null}</div>{soldOut ? <Badge tone="danger">Sold out</Badge> : null}</div>
              <p className="mt-3 text-sm leading-relaxed text-text-secondary">{sku.marketing_summary || sku.description}</p>
              <dl className="mt-5 grid grid-cols-2 gap-x-4 gap-y-3 border-y border-border-subtle py-4"><div><dt className="text-xs text-text-muted">Contract hashrate</dt><dd className="mt-0.5 text-sm font-semibold">{formatHashrate(sku.base_hashrate_ths)}</dd></div><div><dt className="text-xs text-text-muted">Power</dt><dd className="mt-0.5 text-sm font-semibold">{formatPower(sku.base_power_w)}</dd></div><div><dt className="text-xs text-text-muted">Efficiency</dt><dd className="mt-0.5 text-sm font-semibold">{Number(sku.base_efficiency_jth).toFixed(1)} J/TH</dd></div><div><dt className="text-xs text-text-muted">Fee</dt><dd className="mt-0.5 text-sm font-semibold">{formatBps(sku.platform_fee_bps)}</dd></div></dl>

              {projection ? <div className="mt-4 rounded-lg border border-border-subtle p-4"><p className="text-xs uppercase text-text-muted">Projected net / day · {projection.confidence}</p><p className="mt-1 text-lg font-semibold">{formatCrypto(projection.projected_daily_net, { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 })}</p><p className="text-xs text-text-secondary">Range {formatCrypto(projection.min_daily_net, { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 })}–{formatCrypto(projection.max_daily_net, { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 })}</p></div> : null}

              <div className="mt-4"><div className="flex justify-between text-xs"><span className="text-text-muted">Available physical capacity</span><span>{formatHashrate(sku.fleet_available_hashrate_ths)}</span></div><p className="mt-1 text-xs text-text-muted">{sku.fleet_available_units} indicative contract unit{sku.fleet_available_units === 1 ? '' : 's'} available · revalidated at checkout</p></div>
              <div className="mt-auto pt-5"><div className="mb-3 flex justify-between gap-3"><span className="text-xs">{sku.rental_price} {sku.rental_asset}</span><span className="font-semibold">{sku.billing_period}</span></div><div className="flex gap-2"><Button className="flex-1" disabled={soldOut} onClick={() => navigate(tierLocked ? '/verify' : `/checkout/${sku.id}`)} icon={<IconBolt />}>{soldOut ? 'Sold out' : tierLocked ? 'Verify to rent' : 'Rent now'}</Button><Button variant="secondary" onClick={() => navigate(`/marketplace/${sku.id}`)}>Details</Button></div></div>
            </Card>
          )
        })}
      </div>
    </div>
  )
}

function SandboxMarketplace() {
  const navigate = useNavigate()
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const tier = useAuthStore((state) => (sandboxActive ? 0 : (state.user?.kyc_tier ?? 0)))
  const [term, setTerm] = useState(1)

  return (
    <div className="space-y-6">
      <SectionHeading title="Miner marketplace">
        <div className="flex items-center gap-3">
          <label htmlFor="term" className="text-sm whitespace-nowrap text-text-secondary">
            Term
          </label>
          <select
            id="term"
            className="input !w-auto"
            value={term}
            onChange={(event) => setTerm(Number(event.target.value))}
          >
            {[1, 3, 6, 12].map((months) => (
              <option key={months} value={months}>
                {months} month{months === 1 ? '' : 's'}
              </option>
            ))}
          </select>
        </div>
      </SectionHeading>

      <Alert tone="info" title="These are contracts on hardware we operate, not a yield product">
        Each SKU maps to measured hashrate on our own rigs. Capacity remaining is real: when it reaches zero, the
        contract is not sold, because selling hashrate the fleet does not have is how a rental platform becomes an
        unfunded promise.
      </Alert>

      <div className="grid gap-5 lg:grid-cols-3">
        {SANDBOX_SKUS.map((sku) => (
          <SkuCard
            key={sku.id}
            sku={sku}
            term={term}
            tier={tier}
            sandbox={sandboxActive}
            onRent={() => navigate(sandboxActive ? '/onboarding' : '/wallet')}
            onDetails={() => navigate(`/marketplace/${sku.id}`)}
          />
        ))}
      </div>

      <Card>
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-xl text-info-400">
            <IconServer />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-text-primary">Fleet transparency</p>
            <p className="mt-1 text-sm leading-relaxed text-text-secondary">
              Total fleet hashrate, uptime and every pool payout are published per epoch. You can verify that the
              rewards distributed match what the hardware mined.
            </p>
          </div>
          <Button variant="secondary" onClick={() => navigate('/earnings')}>
            View epoch history
          </Button>
        </div>
      </Card>
    </div>
  )
}

function SkuCard({
  sku,
  term,
  tier,
  sandbox,
  onRent,
  onDetails,
}: {
  sku: MinerSku
  term: number
  tier: number
  sandbox: boolean
  onRent: () => void
  onDetails: () => void
}) {
  const projection = SANDBOX_PROJECTIONS[sku.id]
  const effectiveTerm = Math.min(Math.max(term, sku.min_term_periods), sku.max_term_periods)
  const total = Number.parseFloat(sku.rental_price) * effectiveTerm
  const soldPct = sku.total_supply ? (sku.sold_count / sku.total_supply) * 100 : 0
  const soldOut = sku.capacity_remaining === 0
  const tierLocked = tier < sku.requires_kyc_tier
  const hardwareClass = classifyAlgorithm(sku.algorithm)
  const profile = hardwareProfile(hardwareClass)

  return (
    <Card as="article" className="flex flex-col">
      <div className="relative mb-4 overflow-hidden rounded-lg border border-border-subtle bg-surface-2">
        <img
          src={hardwareImage(hardwareClass, sku.image_url)}
          alt={`${sku.name} ${hardwareClass.toUpperCase()} hardware`}
          className="aspect-video w-full object-cover"
          loading="lazy"
        />
        <div className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-2 bg-gradient-to-t from-surface-1/95 to-transparent px-3 py-2">
          <span className="text-xs font-medium text-text-primary">{profile.tagline}</span>
          <Badge tone="info">{hardwareClass.toUpperCase()}</Badge>
        </div>
      </div>
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold text-text-primary">{sku.name}</h2>
            {sku.is_featured ? <Badge tone="success">Popular</Badge> : null}
          </div>
          <p className="mt-0.5 text-xs text-text-muted">
            {sku.algorithm} · rewards in {sku.reward_asset.symbol}
          </p>
          <p className="mt-1 text-xs text-text-secondary">{profile.label} class · {profile.classHashrate}</p>
        </div>
        {soldOut ? <Badge tone="danger">Sold out</Badge> : null}
      </div>

      <p className="mt-3 text-sm leading-relaxed text-text-secondary">{sku.marketing_summary}</p>

      <dl className="mt-5 grid grid-cols-2 gap-x-4 gap-y-3 border-y border-border-subtle py-4">
        <div>
          <dt className="text-xs text-text-muted">Hashrate</dt>
          <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">
            {formatHashrate(sku.base_hashrate_ths)}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-text-muted">Power draw</dt>
          <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">{formatPower(sku.base_power_w)}</dd>
        </div>
        <div>
          <dt className="text-xs text-text-muted">Efficiency</dt>
          <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">
            {Number.parseFloat(sku.base_efficiency_jth).toFixed(1)} J/TH
          </dd>
        </div>
        <div>
          <dt className="text-xs text-text-muted">Platform fee</dt>
          <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">{formatBps(sku.platform_fee_bps)}</dd>
        </div>
      </dl>

      {projection ? (
        <div className="mt-4 rounded-lg border border-border-subtle bg-surface-2/50 p-4">
          <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Projected net, per day</p>
          <p className="tabular mt-1.5 text-lg font-semibold text-text-primary">
            {formatCrypto(projection.projected_daily_net, projection.asset)}
          </p>
          <p className="tabular text-xs text-text-secondary">≈ {formatFiat(projection.projected_daily_net_eur)}</p>

          {/* The range is shown, not hidden. A point estimate with no spread
              implies a fixed yield, which this product does not offer. */}
          <div className="mt-3 border-t border-border-subtle pt-3">
            <div className="flex items-center justify-between text-xs">
              <span className="text-text-muted">Observed range ({projection.based_on_epochs} epochs)</span>
              <Badge tone={projection.confidence === 'high' ? 'success' : 'neutral'}>
                {projection.confidence} confidence
              </Badge>
            </div>
            <p className="tabular mt-1.5 font-mono text-xs text-text-secondary">
              {formatCrypto(projection.min_daily_net)} – {formatCrypto(projection.max_daily_net)}
            </p>
            <p className="mt-2 text-xs leading-relaxed text-text-muted">
              Derived from realised payouts, not a promised rate. Difficulty, price and uptime all move this.
            </p>
          </div>
        </div>
      ) : null}

      <div className="mt-4">
        <div className="flex items-center justify-between text-xs">
          <span className="text-text-muted">Capacity</span>
          <span className="tabular text-text-secondary">
            {sku.total_supply ? `${sku.capacity_remaining ?? 0} of ${sku.total_supply} left` : 'Fleet-limited'}
          </span>
        </div>
        <div className="mt-1.5">
          <ProgressBar value={soldPct} tone={soldOut ? 'danger' : soldPct > 80 ? 'warning' : 'success'} />
        </div>
      </div>

      <div className="mt-auto pt-5">
        <div className="mb-3 flex items-baseline justify-between gap-3">
          <span className="text-xs text-text-muted">
            {effectiveTerm} × {formatCrypto(sku.rental_price, sku.rental_asset)}
          </span>
          <span className="tabular text-lg font-semibold text-text-primary">
            {formatCrypto(total.toFixed(6), sku.rental_asset)}
          </span>
        </div>

        {term < sku.min_term_periods ? (
          <p className="mb-3 text-xs text-warn-400">Minimum term for this contract is {sku.min_term_periods} months.</p>
        ) : null}

        <div className="flex gap-2">
          <Button className="flex-1" onClick={onRent} disabled={soldOut} icon={<IconBolt />}>
            {soldOut ? 'Sold out' : tierLocked ? 'Verify to rent' : 'Rent now'}
          </Button>
          <Button variant="secondary" onClick={onDetails}>
            Details
          </Button>
        </div>

        {tierLocked && !sandbox ? (
          <p className="mt-2.5 flex items-center gap-1.5 text-xs text-warn-400">
            <IconCheck /> Requires tier {sku.requires_kyc_tier} verification
          </p>
        ) : null}
      </div>
    </Card>
  )
}
