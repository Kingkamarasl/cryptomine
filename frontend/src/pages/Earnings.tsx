/**
 * Earnings and epoch history.
 *
 * This page publishes the settlement inputs, not just the payout. Gross pool
 * payout, metered electricity, the platform fee and the distributable total are
 * all shown per epoch, because "here is what we mined and here is what we
 * deducted" is the only version of this page that is actually informative.
 *
 * Shortfalls are rendered as a disclosure. When the fleet underperformed and
 * customers received less than the previous epoch's rate implied, that is stated
 * with the cause - not buried.
 */
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { EarningsChart } from '../components/EarningsChart'
import { IconAlert, IconCalculator, IconChart, IconServer } from '../components/icons'
import { Alert, Badge, Card, CardHeader, SectionHeading, StatCard } from '../components/ui'
import { SANDBOX_EPOCHS } from '../lib/catalog'
import { accrualApi, type AccrualEpoch, type EarningsDailySummary, type RewardProjection, type ShortfallEvent } from '../lib/accrual'
import { formatCrypto, formatDate, formatHashrate, formatPercent } from '../lib/format'
import { SANDBOX_BTC, SANDBOX_EARNINGS_SERIES } from '../lib/sandbox'
import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import { useAuthStore } from '../stores/auth'

export function EarningsPage() {
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  return sandboxActive ? <SandboxEarningsPage /> : <RealEarningsPage />
}

function RealEarningsPage() {
  const { data } = usePlatformMeta()
  const meta = data ?? FALLBACK_META

  const epochsQuery = useQuery({
    queryKey: ['accrual-epochs', 24],
    queryFn: () => accrualApi.epochs(24),
  })
  const earningsQuery = useQuery({
    queryKey: ['accrual-earnings', 90],
    queryFn: () => accrualApi.earnings(90),
  })
  const shortfallsQuery = useQuery({
    queryKey: ['accrual-shortfalls', 24],
    queryFn: () => accrualApi.shortfalls(24),
  })
  const projectionsQuery = useQuery({
    queryKey: ['accrual-projections', { limit: 12 }],
    queryFn: () => accrualApi.projections(undefined, 12),
  })

  const epochs = epochsQuery.data?.results ?? []
  const settled = epochs.filter((epoch) => epoch.status === 'settled' || epoch.status === 'shortfall')
  const earnings = (earningsQuery.data?.results ?? []).slice(0, 30).reverse()
  const shortfalls = shortfallsQuery.data?.results ?? []
  const projections = projectionsQuery.data?.results ?? []
  const assetSymbol = settled[0]?.reward_asset.symbol ?? earnings[0]?.asset.symbol ?? 'BTC'
  const chartData = earnings.map((row: EarningsDailySummary) => ({
    day: row.day,
    gross: Number(row.gross_amount),
    electricity: Number(row.electricity_cost_eur),
    net: Number(row.net_amount),
  }))
  const totalDistributed = settled.reduce((sum, epoch) => sum + Number(epoch.total_distributed), 0)
  const avgUptime =
    settled.reduce((sum, epoch) => sum + Number(epoch.fleet_uptime_pct), 0) / Math.max(settled.length, 1)
  const myEarnings = earnings.reduce((sum, row) => sum + Number(row.net_amount), 0)
  const loading = epochsQuery.isLoading || earningsQuery.isLoading
  const error = epochsQuery.error || earningsQuery.error

  return (
    <div className="space-y-6">
      <SectionHeading title="Earnings &amp; epoch history" />

      <Alert tone="info" title="How a settlement works">
        Every {Math.round(meta.mining.accrual_epoch_minutes / 60)} hours the epoch closes. Pool payouts received in that
        window are netted against metered electricity and the platform fee, then distributed pro-rata. Nothing is
        distributed that the fleet did not mine; incomplete epochs are shown honestly.
      </Alert>

      {error ? <Alert tone="danger" title="Could not load accrual data">{String(error)}</Alert> : null}
      {loading ? <Card><p className="text-sm text-text-secondary">Loading realised epochs and earnings…</p></Card> : null}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="My realised net" value={formatCrypto(myEarnings.toFixed(8), { symbol: assetSymbol, decimals: 8 })} sub="Posted accruals in window" icon={<IconChart />} tone="success" />
        <StatCard label="Fleet distributed" value={formatCrypto(totalDistributed.toFixed(8), { symbol: assetSymbol, decimals: 8 })} sub="Across all customers" />
        <StatCard label="Avg fleet uptime" value={formatPercent(avgUptime, 1)} sub="Measured from rig telemetry" />
        <StatCard label="Shortfall events" value={shortfalls.length} sub={shortfalls.length ? 'Disclosed below' : 'None in this window'} icon={shortfalls.length ? <IconAlert /> : undefined} tone={shortfalls.length ? 'warning' : 'neutral'} />
      </div>

      <Card>
        <CardHeader title="Your daily net reward" subtitle="Gross mined, electricity deducted, and what was credited to you" icon={<IconChart />} action={<Badge tone="neutral">Last {chartData.length} days</Badge>} />
        {chartData.length ? (
          <EarningsChart data={chartData} assetSymbol={assetSymbol} windowLabel="day" />
        ) : (
          <p className="rounded-lg border border-dashed border-border-subtle p-8 text-center text-sm text-text-secondary">No realised accrual epochs yet. Nothing is substituted with simulated earnings.</p>
        )}
      </Card>

      {shortfalls.length ? <RealShortfalls shortfalls={shortfalls} assetSymbol={assetSymbol} /> : null}
      <RealEpochs epochs={epochs} assetSymbol={assetSymbol} />
      <RealProjections projections={projections} />
      <EarningsCalculatorLink />
      <EarningsFactors />
    </div>
  )
}

function RealShortfalls({ shortfalls, assetSymbol }: { shortfalls: ShortfallEvent[]; assetSymbol: string }) {
  return (
    <Card className="border-warn-500/30">
      <CardHeader title="Shortfall disclosure" subtitle="Epochs where output did not fund what was owed" icon={<IconAlert />} />
      <ul className="space-y-3">
        {shortfalls.map((shortfall) => (
          <li key={shortfall.id} className="rounded-lg border border-warn-500/25 bg-warn-500/6 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm font-semibold text-warn-400">{formatDate(shortfall.detected_at)}</p><Badge tone="warning">{shortfall.resolution.replace(/_/g, ' ')}</Badge></div>
            <p className="tabular mt-2 text-sm text-text-primary">Shortfall {formatCrypto(shortfall.shortfall_amount, { symbol: assetSymbol, decimals: 8 })} · actual {formatCrypto(shortfall.actual_distributable, { symbol: assetSymbol, decimals: 8 })} · expected {formatCrypto(shortfall.expected_distributable, { symbol: assetSymbol, decimals: 8 })}</p>
            <p className="mt-2 text-xs leading-relaxed text-text-secondary">{shortfall.detail || 'No additional detail recorded.'}</p>
            <p className="mt-2 text-xs text-text-muted">Cause: {shortfall.reason.replace(/_/g, ' ')}.</p>
          </li>
        ))}
      </ul>
    </Card>
  )
}

function RealEpochs({ epochs, assetSymbol }: { epochs: AccrualEpoch[]; assetSymbol: string }) {
  return (
    <Card>
      <CardHeader title="Epoch settlements" subtitle="Every published input and result" icon={<IconServer />} />
      <div className="overflow-x-auto">
        <table className="w-full min-w-[58rem] text-left text-sm">
          <thead><tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase"><th className="py-2.5 pr-4 font-medium">Epoch</th><th className="py-2.5 pr-4 text-right font-medium">Fleet hashrate</th><th className="py-2.5 pr-4 text-right font-medium">Uptime</th><th className="py-2.5 pr-4 text-right font-medium">Gross payout</th><th className="py-2.5 pr-4 text-right font-medium">Electricity</th><th className="py-2.5 pr-4 text-right font-medium">Distributable</th><th className="py-2.5 pr-4 text-right font-medium">Distributed</th><th className="py-2.5 pr-4 font-medium">Miners</th><th className="py-2.5 font-medium">Status</th></tr></thead>
          <tbody className="divide-y divide-border-subtle">
            {epochs.length === 0 ? <tr><td colSpan={9} className="py-8 text-center text-sm text-text-secondary">No epochs have been recorded.</td></tr> : epochs.map((epoch) => (
              <tr key={epoch.id}>
                <th scope="row" className="py-3 pr-4 font-medium whitespace-nowrap text-text-primary">{formatDate(epoch.period_start)}</th>
                <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-secondary">{formatHashrate(epoch.fleet_hashrate_avg_ths)}</td>
                <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-secondary">{formatPercent(epoch.fleet_uptime_pct, 1)}</td>
                <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-primary">{formatCrypto(epoch.gross_pool_payout, { symbol: assetSymbol, decimals: 8 })}</td>
                <td className="tabular py-3 pr-4 text-right font-mono text-xs text-warn-400">{formatCrypto(epoch.electricity_cost_in_asset, { symbol: assetSymbol, decimals: 8 })}</td>
                <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-primary">{formatCrypto(epoch.distributable_amount, { symbol: assetSymbol, decimals: 8 })}</td>
                <td className="tabular py-3 pr-4 text-right font-mono text-xs text-accent-400">{formatCrypto(epoch.total_distributed, { symbol: assetSymbol, decimals: 8 })}</td>
                <td className="tabular py-3 pr-4 text-text-secondary">{epoch.active_miner_count}</td>
                <td className="py-3"><Badge tone={epoch.status === 'shortfall' ? 'warning' : epoch.status === 'settled' ? 'success' : 'neutral'}>{epoch.status}</Badge></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}

function RealProjections({ projections }: { projections: RewardProjection[] }) {
  return (
    <Card>
      <CardHeader title="Labelled projections" subtitle="Realised-history estimates, never promised yield" />
      {projections.length === 0 ? <p className="text-sm text-text-secondary">No projections are available yet. No advertised rate is shown in their place.</p> : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {projections.map((projection) => (
            <div key={projection.id} className="rounded-lg border border-border-subtle p-4">
              <div className="flex items-center justify-between gap-2"><p className="font-medium">{projection.sku.name}</p><Badge tone={projection.is_stale ? 'warning' : 'info'}>{projection.confidence}</Badge></div>
              <p className="mt-3 text-2xl font-semibold">{formatCrypto(projection.projected_daily_net, { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 })} <span className="text-xs font-normal text-text-muted">/ day</span></p>
              <p className="mt-1 text-xs text-text-muted">Range {formatCrypto(projection.min_daily_net, { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 })}–{formatCrypto(projection.max_daily_net, { symbol: projection.asset.symbol, decimals: projection.asset.decimals ?? 8 })} · {projection.based_on_epochs} epochs</p>
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}

function EarningsFactors() {
  return (
    <Card>
      <CardHeader title="Why your earnings move" />
      <ul className="space-y-3 text-sm text-text-secondary">
        {[
          { label: 'Network difficulty', body: 'A fixed hashrate produces less coin as difficulty rises.' },
          { label: 'Coin price', body: 'Fiat value moves with the market even when coin output is steady.' },
          { label: 'Fleet uptime', body: 'Rig failures and maintenance reduce output for the epoch.' },
          { label: 'Pool luck', body: 'Short-term variance in how many blocks the pool finds.' },
          { label: 'Electricity tariff', body: 'Metered at the facility rate for the epoch.' },
        ].map((item) => (<li key={item.label} className="flex gap-3"><span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-accent-500" aria-hidden="true" /><span><span className="font-medium text-text-primary">{item.label}.</span> {item.body}</span></li>))}
      </ul>
      <Link to="/marketplace" className="btn btn-ghost mt-5 !px-0">See how upgrades affect your share</Link>
    </Card>
  )
}

function EarningsCalculatorLink() {
  return (
    <Card className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-[1.15rem] text-accent-400">
          <IconCalculator />
        </span>
        <div>
          <p className="text-sm font-semibold text-text-primary">Estimate your earnings</p>
          <p className="mt-1 text-sm text-text-secondary">
            Model a contract, or check what rented devices should earn, from the same realised projections shown here.
          </p>
        </div>
      </div>
      <Link to="/calculator" className="btn btn-secondary shrink-0">
        Open calculator
      </Link>
    </Card>
  )
}

function SandboxEarningsPage() {
  const { data } = usePlatformMeta()
  const meta = data ?? FALLBACK_META

  const chartData = SANDBOX_EARNINGS_SERIES.map((point) => ({
    day: point.day,
    gross: point.gross,
    electricity: point.electricity,
    net: point.net,
  }))

  const totalDistributed = SANDBOX_EPOCHS.reduce(
    (sum, epoch) => sum + Number.parseFloat(epoch.total_distributed),
    0,
  )
  const avgUptime =
    SANDBOX_EPOCHS.reduce((sum, epoch) => sum + Number.parseFloat(epoch.fleet_uptime_pct), 0) /
    Math.max(SANDBOX_EPOCHS.length, 1)
  const shortfalls = SANDBOX_EPOCHS.filter((epoch) => epoch.shortfall !== null)

  return (
    <div className="space-y-6">
      <SectionHeading title="Earnings &amp; epoch history" />

      <Alert tone="info" title="How a settlement works">
        Every {Math.round(meta.mining.accrual_epoch_minutes / 60)} hours the epoch closes. Pool payouts received in that
        window are netted against metered electricity and the platform fee, and the remainder is distributed pro-rata by
        contracted hashrate × seconds active. Nothing is distributed that the fleet did not mine.
      </Alert>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Distributed (3 epochs)"
          value={formatCrypto(totalDistributed.toFixed(8), SANDBOX_BTC)}
          sub="Across all customers"
          icon={<IconChart />}
          tone="success"
        />
        <StatCard label="Avg fleet uptime" value={formatPercent(avgUptime, 1)} sub="Measured from rig telemetry" />
        <StatCard
          label="Shortfall events"
          value={shortfalls.length}
          sub={shortfalls.length > 0 ? 'Disclosed below' : 'None in this window'}
          icon={shortfalls.length > 0 ? <IconAlert /> : undefined}
          tone={shortfalls.length > 0 ? 'warning' : 'neutral'}
        />
        <StatCard
          label="Epoch length"
          value={`${Math.round(meta.mining.accrual_epoch_minutes / 60)}h`}
          sub="Reward distribution window"
          icon={<IconServer />}
        />
      </div>

      <Card>
        <CardHeader
          title="Your daily net reward"
          subtitle="Gross mined, electricity deducted, and what was credited to you"
          icon={<IconChart />}
          action={<Badge tone="neutral">Last {chartData.length} epochs</Badge>}
        />
        <EarningsChart data={chartData} assetSymbol="BTC" windowLabel="epoch" />
      </Card>

      {shortfalls.length > 0 ? (
        <Card className="border-warn-500/30">
          <CardHeader
            title="Shortfall disclosure"
            subtitle="Epochs where the fleet mined less than the prior rate implied"
            icon={<IconAlert />}
          />
          <ul className="space-y-3">
            {shortfalls.map((epoch) => {
              if (!epoch.shortfall) return null
              return (
                <li key={epoch.id} className="rounded-lg border border-warn-500/25 bg-warn-500/6 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-semibold text-warn-400">{formatDate(epoch.period_start)}</p>
                    <Badge tone="warning">{epoch.shortfall.resolution.replace(/_/g, ' ')}</Badge>
                  </div>
                  <p className="tabular mt-2 text-sm text-text-primary">
                    Expected {formatCrypto(epoch.shortfall.expected, SANDBOX_BTC)} · distributed{' '}
                    {formatCrypto(epoch.shortfall.actual, SANDBOX_BTC)}
                  </p>
                  <p className="mt-2 text-xs leading-relaxed text-text-secondary">{epoch.shortfall.detail}</p>
                  <p className="mt-2 text-xs text-text-muted">
                    Cause: {epoch.shortfall.reason.replace(/_/g, ' ')}. The gap was not funded from customer deposits.
                  </p>
                </li>
              )
            })}
          </ul>
        </Card>
      ) : null}

      <Card>
        <CardHeader
          title="Epoch settlements"
          subtitle="Every input to the distribution, as settled"
          icon={<IconServer />}
        />
        <div className="overflow-x-auto">
          <table className="w-full min-w-[58rem] text-left text-sm">
            <thead>
              <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                <th scope="col" className="py-2.5 pr-4 font-medium">Epoch</th>
                <th scope="col" className="py-2.5 pr-4 text-right font-medium">Fleet hashrate</th>
                <th scope="col" className="py-2.5 pr-4 text-right font-medium">Uptime</th>
                <th scope="col" className="py-2.5 pr-4 text-right font-medium">Gross payout</th>
                <th scope="col" className="py-2.5 pr-4 text-right font-medium">Electricity</th>
                <th scope="col" className="py-2.5 pr-4 text-right font-medium">Distributable</th>
                <th scope="col" className="py-2.5 pr-4 text-right font-medium">Distributed</th>
                <th scope="col" className="py-2.5 pr-4 font-medium">Miners</th>
                <th scope="col" className="py-2.5 font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-subtle">
              {SANDBOX_EPOCHS.map((epoch) => {
                const electricity = Number.parseFloat(epoch.gross_pool_payout) * 60000 - Number.parseFloat(epoch.distributable_amount) * 60000
                return (
                  <tr key={epoch.id}>
                    <th scope="row" className="py-3 pr-4 font-medium whitespace-nowrap text-text-primary">
                      {formatDate(epoch.period_start)}
                    </th>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-secondary">
                      {formatHashrate(epoch.fleet_hashrate_avg_ths)}
                    </td>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-secondary">
                      {formatPercent(epoch.fleet_uptime_pct, 1)}
                    </td>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-primary">
                      {formatCrypto(epoch.gross_pool_payout, SANDBOX_BTC)}
                    </td>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-warn-400">
                      {formatCrypto((electricity / 60000).toFixed(8), SANDBOX_BTC)}
                    </td>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-text-primary">
                      {formatCrypto(epoch.distributable_amount, SANDBOX_BTC)}
                    </td>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-accent-400">
                      {formatCrypto(epoch.total_distributed, SANDBOX_BTC)}
                    </td>
                    <td className="tabular py-3 pr-4 text-text-secondary">{epoch.active_miner_count}</td>
                    <td className="py-3">
                      <Badge tone={epoch.shortfall ? 'warning' : 'success'}>
                        {epoch.shortfall ? 'shortfall' : epoch.status}
                      </Badge>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        <p className="mt-4 text-xs leading-relaxed text-text-muted">
          Electricity is shown converted to BTC at the epoch rate; it is metered in kWh at the facility tariff and
          deducted before distribution. Pool fees are netted from the gross payout by the pool before it reaches us.
        </p>
      </Card>

      <EarningsCalculatorLink />

      <Card>
        <CardHeader title="Why your earnings move" />
        <ul className="space-y-3 text-sm text-text-secondary">
          {[
            { label: 'Network difficulty', body: 'A fixed hashrate produces less coin as difficulty rises. This is the largest single driver and it is outside our control.' },
            { label: 'Coin price', body: 'Rewards are paid in the mined asset, so their fiat value moves with the market even when the BTC amount is steady.' },
            { label: 'Fleet uptime', body: 'Rig failures and planned maintenance reduce output for the epoch. Each window is logged with its cause.' },
            { label: 'Pool luck', body: 'Short-term variance in how many blocks the pool finds. It averages out over longer windows.' },
            { label: 'Electricity tariff', body: 'Metered at the facility rate for the epoch. Deducted before distribution, never after.' },
          ].map((item) => (
            <li key={item.label} className="flex gap-3">
              <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-accent-500" aria-hidden="true" />
              <span>
                <span className="font-medium text-text-primary">{item.label}.</span> {item.body}
              </span>
            </li>
          ))}
        </ul>
        <Link to="/marketplace" className="btn btn-ghost mt-5 !px-0">
          See how upgrades affect your share
        </Link>
      </Card>
    </div>
  )
}
