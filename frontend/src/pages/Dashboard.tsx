/** Dashboard: balances, fleet-backed hashrate, earnings trend and next steps. */
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'

import { AnnouncementsBanner } from '../components/AnnouncementsBanner'
import { EarningsChart } from '../components/EarningsChart'
import { IconArrowRight, IconBolt, IconChart, IconClock, IconShield, IconWallet } from '../components/icons'
import { Alert, Badge, Button, Card, CardHeader, EmptyState, KeyValue, ProgressBar, StatCard } from '../components/ui'
import { accrualApi } from '../lib/accrual'
import { api } from '../lib/api'
import { formatCrypto, formatFiat, formatHashrate, formatPercent, timeAgo } from '../lib/format'
import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import {
  SANDBOX_BALANCES,
  SANDBOX_EARNINGS_SERIES,
  SANDBOX_LEDGER,
  SANDBOX_MINERS,
} from '../lib/sandbox'
import { selectKycTier, useAuthStore } from '../stores/auth'
import type { Balance } from '../lib/types'

const ENTRY_TYPE_LABEL: Record<string, string> = {
  deposit: 'Deposit',
  withdrawal: 'Withdrawal',
  withdrawal_fee: 'Network fee',
  rental_fee: 'Miner rental',
  hardware_purchase: 'Hardware upgrade',
  renewal: 'Renewal',
  refund: 'Refund',
  mining_reward: 'Mining reward',
  electricity_cost: 'Electricity',
  platform_fee: 'Platform fee',
  adjustment: 'Adjustment',
  sandbox_grant: 'Sandbox grant',
}

/**
 * Blended platform fee shown in the summary card. Read from the SKU the customer
 * actually holds once the catalogue endpoint lands in milestone 2 - it is a
 * constant here only because there is no live SKU to read yet.
 */
const PLATFORM_FEE_LABEL = '10%'

export function DashboardPage() {
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  return sandboxActive ? <SandboxDashboardPage /> : <RealDashboardPage />
}

interface RealMiner {
  id: string
  name: string
  sku_name: string
  status: string
  effective_hashrate_ths: string
  uptime_pct: string
  expires_at: string | null
  days_remaining?: number
}

interface LedgerLine {
  id: string
  entry_type: string
  description: string
  amount: string
  eur_value?: string
  posted_at: string
  asset: { symbol: string }
}

function RealDashboardPage() {
  const navigate = useNavigate()
  const tier = useAuthStore(selectKycTier)

  const balancesQuery = useQuery({
    queryKey: ['ledger-balances'],
    queryFn: () => api.get<Balance[]>('/ledger/balances/'),
  })
  const minersQuery = useQuery({
    queryKey: ['my-miners'],
    queryFn: () => api.get<RealMiner[]>('/miners/mine/'),
  })
  const earningsQuery = useQuery({
    queryKey: ['accrual-earnings', 30],
    queryFn: () => accrualApi.earnings(30),
  })
  const epochsQuery = useQuery({
    queryKey: ['accrual-epochs', 5],
    queryFn: () => accrualApi.epochs(5),
  })
  const statementQuery = useQuery({
    queryKey: ['ledger-statement', 'recent'],
    queryFn: () => api.get<{ results: LedgerLine[] }>('/ledger/statement/', { query: { page_size: 5 } }),
  })

  const balances = balancesQuery.data ?? []
  const miners = minersQuery.data ?? []
  const earnings = (earningsQuery.data?.results ?? []).slice(0, 14).reverse()
  const epochs = epochsQuery.data?.results ?? []
  const statement = statementQuery.data?.results ?? []
  const totalEur = balances.reduce((sum, balance) => sum + Number(balance.eur_value), 0)

  const totalHashrate = miners
    .filter((miner) => miner.status === 'active')
    .reduce((sum, miner) => sum + Number(miner.effective_hashrate_ths), 0)
  const avgUptime = miners.length
    ? miners.reduce((sum, miner) => sum + Number(miner.uptime_pct), 0) / miners.length
    : 0
  const realisedNet = earnings.reduce((sum, row) => sum + Number(row.net_amount), 0)
  const latestEpoch = epochs[0]
  const assetSymbol = balances[0]?.asset.symbol ?? latestEpoch?.reward_asset.symbol ?? 'BTC'
  const assetDecimals = balances[0]?.asset.decimals ?? 8
  const chartData = earnings.map((row) => ({
    day: row.day,
    gross: Number(row.gross_amount),
    electricity: Number(row.electricity_cost_eur),
    net: Number(row.net_amount),
  }))
  const loading = balancesQuery.isLoading || minersQuery.isLoading || earningsQuery.isLoading
  const error = balancesQuery.error || minersQuery.error || earningsQuery.error || epochsQuery.error

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Dashboard</h1>
          <p className="mt-1 text-sm text-text-secondary">Real balances, provisioned miners and realised accruals. Rewards are variable.</p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" onClick={() => navigate('/marketplace')}>Rent a miner</Button>
          <Button onClick={() => navigate('/wallet')} icon={<IconWallet />}>Deposit</Button>
        </div>
      </div>

      <AnnouncementsBanner />

      {tier < 2 ? (
        <Alert tone="warning" title="Withdrawals are locked">
          Identity verification is required before funds can leave the platform.{' '}
          <Link to="/verify" className="font-medium text-warn-400 underline">Verify now</Link>
        </Alert>
      ) : null}
      {error ? <Alert tone="danger" title="Could not load every dashboard figure">{String(error)}</Alert> : null}
      {loading ? <Card><p className="text-sm text-text-secondary">Loading verified account data…</p></Card> : null}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Portfolio value" value={formatFiat(totalEur)} sub={balances.map((balance) => formatCrypto(balance.available, balance.asset)).join(' · ') || 'No funded assets'} icon={<IconWallet />} tone="success" />
        <StatCard label="Active hashrate" value={formatHashrate(totalHashrate)} sub={`${miners.filter((miner) => miner.status === 'active').length} active miner${miners.length === 1 ? '' : 's'}`} icon={<IconBolt />} tone="info" />
        <StatCard label="Realised net" value={formatCrypto(realisedNet.toFixed(8), { symbol: assetSymbol, decimals: assetDecimals })} sub="Settled accruals in recent window" icon={<IconChart />} />
        <StatCard label="Fleet uptime" value={formatPercent(avgUptime, 1)} sub="Across your provisioned contracts" icon={<IconShield />} tone={avgUptime >= 95 ? 'success' : avgUptime > 0 ? 'warning' : 'neutral'} />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Earnings trend" subtitle="Realised daily accruals; no synthetic income" icon={<IconChart />} action={<Badge tone="neutral">Last {chartData.length} days</Badge>} />
          {chartData.length ? <EarningsChart data={chartData} assetSymbol={assetSymbol} windowLabel="day" /> : <p className="rounded-lg border border-dashed border-border-subtle p-8 text-center text-sm text-text-secondary">No settled earnings yet. No simulated series is shown.</p>}
        </Card>

        <Card>
          <CardHeader title="Your miners" icon={<IconBolt />} action={<Badge tone="neutral">{miners.length}</Badge>} />
          {miners.length === 0 ? (
            <EmptyState title="No miners yet" icon={<IconBolt />}>Rent hashrate from the catalogue. Provisioned contracts will appear here.</EmptyState>
          ) : (
            <ul className="space-y-3">
              {miners.slice(0, 5).map((miner) => (
                <li key={miner.id}>
                  <Link to={`/miners/${miner.id}`} className="block rounded-lg border border-border-subtle bg-surface-2/50 p-3 transition-colors hover:border-accent-500/40">
                    <div className="flex items-center justify-between gap-2"><span className="truncate text-sm font-medium text-text-primary">{miner.name || miner.sku_name}</span><Badge tone={miner.status === 'active' ? 'success' : 'neutral'}>{miner.status}</Badge></div>
                    <p className="tabular mt-1 text-xs text-text-secondary">{formatHashrate(miner.effective_hashrate_ths)}</p>
                    {miner.days_remaining != null ? <p className="mt-1 text-xs text-text-muted">{miner.days_remaining} days remaining</p> : null}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title="Recent epochs" icon={<IconClock />} />
          {epochs.length === 0 ? <p className="text-sm text-text-secondary">No epoch transparency records yet.</p> : (
            <ul className="space-y-2">
              {epochs.slice(0, 5).map((epoch) => (
                <li key={epoch.id} className="flex items-center justify-between gap-3 rounded-lg border border-border-subtle p-3 text-sm">
                  <span className="truncate">{epoch.algorithm} · {new Date(epoch.period_end).toLocaleDateString()}</span>
                  <span className="flex items-center gap-2"><Badge tone={epoch.status === 'shortfall' ? 'warning' : 'neutral'}>{epoch.status}</Badge><span className="font-mono text-xs">{epoch.total_distributed}</span></span>
                </li>
              ))}
            </ul>
          )}
          <Link to="/earnings" className="btn btn-ghost mt-4 !px-0">Epoch transparency</Link>
        </Card>

        <Card>
          <CardHeader title="Recent activity" icon={<IconChart />} />
          {statementQuery.isLoading ? <p className="text-sm text-text-secondary">Loading account activity…</p> : statement.length === 0 ? <p className="text-sm text-text-secondary">No posted journal activity yet.</p> : (
            <ul className="space-y-2">
              {statement.map((line) => (
                <li key={line.id} className="rounded-lg border border-border-subtle p-3 text-sm">
                  <div className="flex items-center justify-between gap-3"><span className="truncate font-medium">{line.description || line.entry_type}</span><span className={Number(line.amount) >= 0 ? 'text-accent-400' : 'text-danger-400'}>{formatCrypto(line.amount, { symbol: line.asset.symbol, decimals: 8 })} {line.asset.symbol}</span></div>
                  <p className="mt-1 text-xs text-text-muted">{line.entry_type.replace(/_/g, ' ')} · {timeAgo(line.posted_at)}</p>
                </li>
              ))}
            </ul>
          )}
          <Button variant="secondary" className="mt-4" onClick={() => navigate('/wallet')}>Open wallet</Button>
        </Card>
      </div>
    </div>
  )
}

function SandboxDashboardPage() {
  const navigate = useNavigate()
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const tier = useAuthStore(selectKycTier)
  const { data } = usePlatformMeta()
  const meta = data ?? FALLBACK_META

  const balances = SANDBOX_BALANCES
  const miners = SANDBOX_MINERS
  const totalHashrate = miners.reduce((sum, miner) => sum + Number.parseFloat(miner.effective_hashrate_ths), 0)
  const totalEur = balances.reduce((sum, balance) => sum + Number.parseFloat(balance.eur_value), 0)
  const netLifetime = miners.reduce((sum, miner) => sum + Number.parseFloat(miner.lifetime_net_reward), 0)
  const avgUptime = miners.length
    ? miners.reduce((sum, miner) => sum + Number.parseFloat(miner.uptime_pct), 0) / miners.length
    : 0

  const chartData = SANDBOX_EARNINGS_SERIES.map((point) => ({
    day: point.day,
    gross: point.gross,
    electricity: point.electricity,
    net: point.net,
  }))

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">Dashboard</h1>
          <p className="mt-1 text-sm text-text-secondary">
            {sandboxActive
              ? 'Simulated figures. Nothing here can be deposited or withdrawn.'
              : 'Your fleet-backed hashrate and earnings.'}
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" onClick={() => navigate('/marketplace')}>
            Rent a miner
          </Button>
          <Button onClick={() => navigate('/wallet')} icon={<IconWallet />}>
            Deposit
          </Button>
        </div>
      </div>

      {tier < 2 && !sandboxActive ? (
        <Alert tone="warning" title="Withdrawals are locked">
          Identity verification is required before funds can leave the platform. Depositing and renting work at your
          current tier.{' '}
          <Link to="/verify" className="font-medium text-warn-400 underline">
            Verify now
          </Link>
        </Alert>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Portfolio value"
          value={formatFiat(totalEur)}
          sub={balances.map((balance) => formatCrypto(balance.available, balance.asset)).join(' · ')}
          icon={<IconWallet />}
          tone="success"
        />
        <StatCard
          label="Active hashrate"
          value={formatHashrate(totalHashrate)}
          sub={`${miners.length} miner${miners.length === 1 ? '' : 's'} running`}
          icon={<IconBolt />}
          tone="info"
        />
        <StatCard
          label="Lifetime net reward"
          value={formatCrypto(netLifetime, SANDBOX_BALANCES[1]?.asset)}
          sub={`After electricity and the ${PLATFORM_FEE_LABEL} platform fee`}
          icon={<IconChart />}
        />
        <StatCard
          label="Fleet uptime"
          value={formatPercent(avgUptime, 1)}
          sub="Rolling 30 days, measured from rig telemetry"
          icon={<IconShield />}
          tone={avgUptime >= 95 ? 'success' : 'warning'}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader
            title="Earnings trend"
            subtitle="Gross mined, electricity deducted, and the net credited to you"
            icon={<IconChart />}
            action={<Badge tone="neutral">Last {chartData.length} epochs</Badge>}
          />
          <EarningsChart data={chartData} assetSymbol="BTC" windowLabel="epoch" />
        </Card>

        <Card>
          <CardHeader title="Your miners" icon={<IconBolt />} />
          {miners.length === 0 ? (
            <EmptyState title="No miners yet" icon={<IconBolt />}>
              Rent hashrate from the catalogue to start earning a share of what the fleet mines.
            </EmptyState>
          ) : (
            <ul className="space-y-3">
              {miners.map((miner) => {
                const remaining = miner.days_remaining ?? 0
                const totalDays = Math.max(remaining + 30, 1)
                return (
                  <li key={miner.id}>
                    <Link
                      to={`/miners/${miner.id}`}
                      className="block rounded-lg border border-border-subtle bg-surface-2/50 p-3 transition-colors hover:border-accent-500/40"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-sm font-medium text-text-primary">
                          {miner.name || miner.sku.name}
                        </span>
                        <Badge tone={miner.status === 'active' ? 'success' : 'neutral'}>{miner.status}</Badge>
                      </div>
                      <p className="tabular mt-1 text-xs text-text-secondary">
                        {formatHashrate(miner.effective_hashrate_ths)} · {miner.algorithm}
                      </p>
                      <div className="mt-2.5">
                        <ProgressBar value={(remaining / totalDays) * 100} tone={remaining < 7 ? 'warning' : 'success'} />
                        <p className="mt-1.5 text-xs text-text-muted">
                          {remaining > 0 ? `${remaining} days left in term` : 'Term ended'}
                        </p>
                      </div>
                    </Link>
                  </li>
                )
              })}
            </ul>
          )}
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Recent activity" subtitle="Every movement is a balanced ledger entry" icon={<IconChart />} />
          <div className="overflow-x-auto">
            <table className="w-full min-w-[34rem] text-left text-sm">
              <thead>
                <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                  <th scope="col" className="py-2.5 pr-4 font-medium">Type</th>
                  <th scope="col" className="py-2.5 pr-4 font-medium">Description</th>
                  <th scope="col" className="py-2.5 pr-4 text-right font-medium">Amount</th>
                  <th scope="col" className="py-2.5 text-right font-medium">When</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {SANDBOX_LEDGER.map((line) => {
                  const negative = line.amount.startsWith('-')
                  return (
                    <tr key={line.id}>
                      <td className="py-3 pr-4">
                        <Badge tone={negative ? 'danger' : 'success'}>
                          {ENTRY_TYPE_LABEL[line.entry_type] ?? line.entry_type}
                        </Badge>
                      </td>
                      <td className="py-3 pr-4 text-text-secondary">{line.description}</td>
                      <td className="tabular py-3 pr-4 text-right font-mono text-xs">
                        <span className={negative ? 'text-danger-400' : 'text-accent-400'}>
                          {formatCrypto(line.amount, line.asset)}
                        </span>
                      </td>
                      <td className="py-3 text-right text-xs whitespace-nowrap text-text-muted">
                        {timeAgo(line.posted_at)}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </Card>

        <Card>
          <CardHeader title="How your reward is calculated" icon={<IconShield />} />
          <dl>
            <KeyValue label="Distribution">Pro-rata on actual output</KeyValue>
            <KeyValue label="Epoch length">
              {Math.round(meta.mining.accrual_epoch_minutes / 60)} hours
            </KeyValue>
            <KeyValue label="Pool payout">Added to the epoch pool</KeyValue>
            <KeyValue label="Electricity">Deducted at metered kWh</KeyValue>
            <KeyValue label="Platform fee">Deducted in basis points</KeyValue>
            <KeyValue label="Guaranteed rate">
              <span className="text-warn-400">None - rewards vary</span>
            </KeyValue>
          </dl>
          <p className="mt-4 text-xs leading-relaxed text-text-muted">
            If the fleet mines less than projected in an epoch, the shortfall is recorded and disclosed. Payouts are
            never funded from other customers' deposits.
          </p>
          <Link to="/earnings" className="btn btn-ghost mt-4 w-full">
            See epoch history <IconArrowRight />
          </Link>
        </Card>
      </div>
    </div>
  )
}
