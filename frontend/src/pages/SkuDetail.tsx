/** SKU detail: full spec sheet, compatible upgrades and the reward mechanics. */
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { IconArrowLeft, IconBolt, IconChip } from '../components/icons'
import { Alert, Badge, Button, Card, CardHeader, KeyValue, SectionHeading } from '../components/ui'
import { accrualApi } from '../lib/accrual'
import { api } from '../lib/api'
import { SANDBOX_MODULES, SANDBOX_PROJECTIONS, SANDBOX_SKUS } from '../lib/catalog'
import { formatBps, formatCrypto, formatFiat, formatHashrate, formatPower } from '../lib/format'
import { classifyAlgorithm, hardwareImage, hardwareProfile, hardwareSpecRows } from '../lib/hardware'
import { isUuid } from '../lib/ids'
import { selectKycTier, useAuthStore } from '../stores/auth'

const MODULE_TYPE_LABEL: Record<string, string> = {
  gpu: 'GPU',
  ram: 'Memory',
  psu: 'Power supply',
  cooling: 'Cooling',
  storage: 'Storage',
  asic_board: 'Hashboard',
  firmware: 'Firmware',
  network: 'Network',
}

export function SkuDetailPage() {
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  return sandboxActive ? <SandboxSkuDetailPage /> : <RealSkuDetailPage />
}

interface RealSkuDetail {
  id: string
  name: string
  slug: string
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
  platform_fee_bps: number
  meter_electricity: boolean
  reward_mode: string
  capacity_remaining: number | null
  total_supply: number | null
  specs: Record<string, unknown>
  hardware_class: 'asic' | 'gpu' | 'cpu'
  reference_hardware: string
  image_url: string
}

function RealSkuDetailPage() {
  const { skuUuid } = useParams()
  const navigate = useNavigate()
  const tier = useAuthStore(selectKycTier)
  // Opaque UUIDs only: links never carry slugs, and a malformed param
  // renders not-found without any API call.
  const validParam = isUuid(skuUuid)
  const skuQuery = useQuery({
    queryKey: ['real-sku', skuUuid],
    queryFn: async () => {
      const skus = await api.get<RealSkuDetail[]>('/miners/skus/')
      const match = skus.find((entry) => entry.id === skuUuid)
      if (!match) throw new Error('That plan is not in the catalogue.')
      return match
    },
    enabled: validParam,
  })
  const projectionsQuery = useQuery({
    queryKey: ['accrual-projections', { sku: skuQuery.data?.id, limit: 1 }],
    queryFn: () => accrualApi.projections(skuQuery.data?.id, 1),
    enabled: Boolean(skuQuery.data?.id),
  })
  const sku = skuQuery.data
  const projection = projectionsQuery.data?.results[0]

  if (skuQuery.isLoading) return <Card><p className="text-sm text-text-secondary">Loading contract…</p></Card>
  if (!sku) {
    return <div className="space-y-4"><SectionHeading title="Contract not found" /><Alert tone="warning">{String(skuQuery.error ?? 'That plan is not in the catalogue.')}</Alert><Button variant="secondary" onClick={() => navigate('/marketplace')} icon={<IconArrowLeft />}>Back to marketplace</Button></div>
  }

  const profile = hardwareProfile(sku.hardware_class)
  const specRows = hardwareSpecRows(sku.specs).filter((row) => row.label !== 'Cooling')

  return (
    <div className="space-y-6">
      <Link to="/marketplace" className="btn btn-ghost !px-0 text-text-secondary"><IconArrowLeft className="text-lg" /> Marketplace</Link>
      <SectionHeading title={sku.name}><div className="flex flex-wrap gap-2"><Badge tone="info">{sku.hardware_class.toUpperCase()}</Badge><Badge tone="neutral">{sku.algorithm}</Badge><Badge tone="info">{sku.tier_name || 'Standard'}</Badge>{sku.capacity_remaining === 0 ? <Badge tone="danger">Sold out</Badge> : null}</div></SectionHeading>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <div className="relative overflow-hidden rounded-xl border border-border-subtle bg-surface-2">
            <img
              src={hardwareImage(sku.hardware_class, sku.image_url)}
              alt={`${sku.name} ${sku.hardware_class.toUpperCase()} hardware`}
              className="aspect-video w-full object-cover"
              loading="lazy"
            />
            <div className="absolute inset-x-0 bottom-0 flex flex-wrap items-center justify-between gap-2 bg-gradient-to-t from-surface-1/95 to-transparent px-4 py-3">
              <div>
                <p className="text-sm font-medium text-text-primary">{profile.tagline}</p>
                <p className="text-xs text-text-secondary">{profile.bestFor}</p>
              </div>
              <Badge tone="info">{sku.hardware_class.toUpperCase()}</Badge>
            </div>
          </div>
          <Card><CardHeader title="Specification" subtitle="Nameplate figures for contracted capacity" icon={<IconBolt />} /><dl><KeyValue label="Hardware class">{sku.hardware_class.toUpperCase()}</KeyValue>{sku.reference_hardware ? <KeyValue label="Modelled on">{sku.reference_hardware}</KeyValue> : null}<KeyValue label="Virtual capacity">{formatHashrate(sku.base_hashrate_ths)}</KeyValue><KeyValue label="Power draw">{formatPower(sku.base_power_w)}</KeyValue><KeyValue label="Efficiency">{Number(sku.base_efficiency_jth).toFixed(2)} J/TH</KeyValue><KeyValue label="Reward asset">{sku.reward_asset}</KeyValue><KeyValue label="Cooling">{String(sku.specs?.cooling ?? 'Not published')}</KeyValue>{specRows.map((row) => <KeyValue key={row.label} label={row.label}>{row.value}</KeyValue>)}</dl></Card>
          <Card><CardHeader title={`${profile.label} class reference`} subtitle="Indicative class figures; contract capacity is a normalised virtual allocation" /><p className="text-sm leading-relaxed text-text-secondary">{profile.summary}</p><dl className="mt-4 grid gap-3 sm:grid-cols-3"><div><dt className="text-xs text-text-muted">Class hashrate</dt><dd className="mt-0.5 text-sm font-semibold">{profile.classHashrate}</dd></div><div><dt className="text-xs text-text-muted">Class power</dt><dd className="mt-0.5 text-sm font-semibold">{profile.classPower}</dd></div><div><dt className="text-xs text-text-muted">Class efficiency</dt><dd className="mt-0.5 text-sm font-semibold">{profile.classEfficiency}</dd></div></dl><ul className="mt-4 space-y-2">{profile.models.map((model) => <li key={model.model} className="rounded-lg border border-border-subtle bg-surface-2/30 px-3 py-2 text-sm"><div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1"><span className="font-medium">{model.model} <span className="text-xs font-normal text-text-muted">· {model.maker}</span></span><span className="font-mono text-xs text-accent-400">{model.performance}</span></div><p className="mt-0.5 font-mono text-xs text-text-secondary">{model.power}</p></li>)}</ul></Card>
          <Card><CardHeader title="Description" /><p className="text-sm leading-relaxed text-text-secondary">{sku.description}</p>{sku.marketing_summary ? <p className="mt-3 text-sm text-text-primary">{sku.marketing_summary}</p> : null}</Card>
        </div>
        <div className="space-y-6">
          <Card><CardHeader title="Rental terms" /><dl><KeyValue label="Price"><span className="font-mono">{sku.rental_price} {sku.rental_asset}</span> / {sku.billing_period}</KeyValue><KeyValue label="Term">{sku.min_term_periods}–{sku.max_term_periods}</KeyValue><KeyValue label="Platform fee">{formatBps(sku.platform_fee_bps)}</KeyValue><KeyValue label="Electricity">{sku.meter_electricity ? 'Metered per kWh' : 'Flat/included rate'}</KeyValue><KeyValue label="Reward mode">{sku.reward_mode === 'pro_rata_actual' ? 'Pro-rata actual' : 'Fixed rate'}</KeyValue></dl><Button className="mt-5 w-full" onClick={() => navigate(tier < sku.requires_kyc_tier ? '/verify' : `/checkout/${sku.id}`)} disabled={sku.capacity_remaining === 0}>{sku.capacity_remaining === 0 ? 'Sold out' : tier < sku.requires_kyc_tier ? 'Verify to rent' : 'Rent this contract'}</Button></Card>
          {projection ? <Card><CardHeader title="Projected earnings" subtitle={`Rolling ${projection.based_on_epochs}-epoch average`} /><p className="text-2xl font-semibold">{formatCrypto(projection.projected_daily_net, { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 })}</p><p className="text-sm text-text-secondary">≈ {formatFiat(projection.projected_daily_net_eur)} per day</p><Alert tone="warning">Projection from realised epochs, not a promised rate.</Alert></Card> : <Card><CardHeader title="Projection unavailable" /><p className="text-sm text-text-secondary">No realised projection has been computed for this SKU. No advertised yield is shown.</p></Card>}
        </div>
      </div>
    </div>
  )
}

function SandboxSkuDetailPage() {
  const { skuUuid } = useParams()
  const navigate = useNavigate()
  const sku = SANDBOX_SKUS.find((entry) => entry.id === skuUuid)

  if (!sku) {
    return (
      <div className="space-y-4">
        <SectionHeading title="Contract not found" />
        <Alert tone="warning">That plan is not in the catalogue.</Alert>
        <Button variant="secondary" onClick={() => navigate('/marketplace')} icon={<IconArrowLeft />}>
          Back to marketplace
        </Button>
      </div>
    )
  }

  const projection = SANDBOX_PROJECTIONS[sku.id]
  const hardwareClass = classifyAlgorithm(sku.algorithm)
  const profile = hardwareProfile(hardwareClass)
  // Compatibility is filtered server-side in milestone 2 by the SKU's algorithm
  // and the module's compatible_skus relation.
  const compatible = SANDBOX_MODULES

  return (
    <div className="space-y-6">
      <Link to="/marketplace" className="btn btn-ghost !px-0 text-text-secondary">
        <IconArrowLeft className="text-lg" /> Marketplace
      </Link>

      <SectionHeading title={sku.name}>
        <div className="flex flex-wrap gap-2">
          <Badge tone="info">{hardwareClass.toUpperCase()}</Badge>
          <Badge tone="neutral">{sku.algorithm}</Badge>
          <Badge tone="info">Tier {sku.tier_name}</Badge>
          {sku.capacity_remaining === 0 ? <Badge tone="danger">Sold out</Badge> : null}
        </div>
      </SectionHeading>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <div className="relative overflow-hidden rounded-xl border border-border-subtle bg-surface-2">
            <img src={hardwareImage(hardwareClass, sku.image_url)} alt={`${sku.name} ${hardwareClass.toUpperCase()} hardware`} className="aspect-video w-full object-cover" loading="lazy" />
            <div className="absolute inset-x-0 bottom-0 flex flex-wrap items-center justify-between gap-2 bg-gradient-to-t from-surface-1/95 to-transparent px-4 py-3">
              <div>
                <p className="text-sm font-medium text-text-primary">{profile.tagline}</p>
                <p className="text-xs text-text-secondary">{profile.bestFor}</p>
              </div>
              <Badge tone="info">{hardwareClass.toUpperCase()}</Badge>
            </div>
          </div>
          <Card>
            <CardHeader title="Specification" subtitle="Nameplate figures for the contracted capacity" icon={<IconBolt />} />
            <dl>
              <KeyValue label="Contracted hashrate">{formatHashrate(sku.base_hashrate_ths)}</KeyValue>
              <KeyValue label="Power draw">{formatPower(sku.base_power_w)}</KeyValue>
              <KeyValue label="Efficiency">{Number.parseFloat(sku.base_efficiency_jth).toFixed(2)} J/TH</KeyValue>
              <KeyValue label="Algorithm">{sku.algorithm}</KeyValue>
              <KeyValue label="Reward asset">{sku.reward_asset.symbol}</KeyValue>
              <KeyValue label="Cooling">{String(sku.specs.cooling ?? 'air')}</KeyValue>
            </dl>
          </Card>

          <Card>
            <CardHeader title={`${profile.label} class reference`} subtitle="Indicative class figures; contract capacity is a normalised virtual allocation" />
            <p className="text-sm leading-relaxed text-text-secondary">{profile.summary}</p>
            <dl className="mt-4 grid gap-3 sm:grid-cols-3">
              <div><dt className="text-xs text-text-muted">Class hashrate</dt><dd className="mt-0.5 text-sm font-semibold">{profile.classHashrate}</dd></div>
              <div><dt className="text-xs text-text-muted">Class power</dt><dd className="mt-0.5 text-sm font-semibold">{profile.classPower}</dd></div>
              <div><dt className="text-xs text-text-muted">Class efficiency</dt><dd className="mt-0.5 text-sm font-semibold">{profile.classEfficiency}</dd></div>
            </dl>
            <ul className="mt-4 space-y-2">
              {profile.models.map((model) => (
                <li key={model.model} className="rounded-lg border border-border-subtle bg-surface-2/30 px-3 py-2 text-sm">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                    <span className="font-medium">{model.model} <span className="text-xs font-normal text-text-muted">· {model.maker}</span></span>
                    <span className="font-mono text-xs text-accent-400">{model.performance}</span>
                  </div>
                  <p className="mt-0.5 font-mono text-xs text-text-secondary">{model.power}</p>
                </li>
              ))}
            </ul>
          </Card>

          <Card>
            <CardHeader title="Compatible upgrades" subtitle="Fitted after purchase; they persist for the contract term" icon={<IconChip />} />
            <div className="overflow-x-auto">
              <table className="w-full min-w-[36rem] text-left text-sm">
                <thead>
                  <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                    <th scope="col" className="py-2.5 pr-4 font-medium">Module</th>
                    <th scope="col" className="py-2.5 pr-4 font-medium">Type</th>
                    <th scope="col" className="py-2.5 pr-4 text-right font-medium">Hashrate</th>
                    <th scope="col" className="py-2.5 pr-4 text-right font-medium">Power</th>
                    <th scope="col" className="py-2.5 text-right font-medium">Price</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  {compatible.map((module) => {
                    const power = Number.parseFloat(module.power_draw_w_delta)
                    return (
                      <tr key={module.id}>
                        <th scope="row" className="py-3 pr-4 font-medium text-text-primary">
                          {module.name}
                          <span className="mt-0.5 block text-xs font-normal text-text-muted">{module.tier_label}</span>
                        </th>
                        <td className="py-3 pr-4 text-text-secondary">
                          {MODULE_TYPE_LABEL[module.module_type] ?? module.module_type}
                        </td>
                        <td className="tabular py-3 pr-4 text-right font-mono text-xs text-accent-400">
                          +{formatHashrate(module.hashrate_bonus_ths)}
                        </td>
                        <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-secondary">
                          {power > 0 ? '+' : ''}
                          {formatPower(module.power_draw_w_delta)}
                        </td>
                        <td className="tabular py-3 text-right font-mono text-xs text-text-primary">
                          {formatCrypto(module.price, module.price_asset)}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-text-muted">
              Power deltas are metered. An upgrade that adds hashrate also adds to the electricity deduction each epoch.
            </p>
          </Card>

          <Card>
            <CardHeader title="Description" />
            <p className="text-sm leading-relaxed text-text-secondary">{sku.description}</p>
          </Card>
        </div>

        <div className="space-y-6">
          <Card>
            <CardHeader title="Rental terms" />
            <dl>
              <KeyValue label="Price">
                {formatCrypto(sku.rental_price, sku.rental_asset)} / {sku.billing_period}
              </KeyValue>
              <KeyValue label="Term">
                {sku.min_term_periods}–{sku.max_term_periods} {sku.billing_period}s
              </KeyValue>
              <KeyValue label="Platform fee">{formatBps(sku.platform_fee_bps)}</KeyValue>
              <KeyValue label="Electricity">{sku.meter_electricity ? 'Metered per kWh' : `Flat ${formatBps(0)}`}</KeyValue>
              <KeyValue label="Pool fee">{sku.platform_fee_bps > 0 ? 'Passed through' : 'Absorbed'}</KeyValue>
              <KeyValue label="Reward mode">
                {sku.reward_mode === 'pro_rata_actual' ? 'Pro-rata actual' : 'Fixed rate'}
              </KeyValue>
            </dl>
            <Button className="mt-5 w-full" onClick={() => navigate('/wallet')} disabled={sku.capacity_remaining === 0}>
              {sku.capacity_remaining === 0 ? 'Sold out' : 'Rent this contract'}
            </Button>
            {sku.capacity_remaining !== null && sku.capacity_remaining > 0 ? (
              <p className="tabular mt-2.5 text-center text-xs text-text-muted">
                {sku.capacity_remaining} of {sku.total_supply} remaining
              </p>
            ) : null}
          </Card>

          {projection ? (
            <Card>
              <CardHeader title="Projected earnings" subtitle={`Rolling ${projection.based_on_epochs}-epoch average`} />
              <p className="tabular text-2xl font-semibold text-text-primary">
                {formatCrypto(projection.projected_daily_net, projection.asset)}
              </p>
              <p className="tabular text-sm text-text-secondary">≈ {formatFiat(projection.projected_daily_net_eur)} per day</p>

              <div className="mt-4 border-t border-border-subtle pt-4">
                <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Observed range</p>
                <p className="tabular mt-1 font-mono text-sm text-text-secondary">
                  {formatCrypto(projection.min_daily_net)} – {formatCrypto(projection.max_daily_net)}
                </p>
                <Badge tone={projection.confidence === 'high' ? 'success' : 'neutral'} className="mt-2">
                  {projection.confidence} confidence
                </Badge>
              </div>

              <Alert tone="warning">
                This is a projection from realised epochs, not a promised rate. Difficulty, coin price and rig uptime all
                move it, and a shortfall is disclosed rather than covered from elsewhere.
              </Alert>
            </Card>
          ) : null}
        </div>
      </div>
    </div>
  )
}
