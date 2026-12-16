/** List of the customer's miners, with upgrade headroom and term status. */
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'

import { IconArrowRight, IconBolt, IconChip } from '../components/icons'
import { Badge, Button, Card, EmptyState, ProgressBar, SectionHeading, StatCard } from '../components/ui'
import { api } from '../lib/api'
import { formatCrypto, formatHashrate, formatPercent, formatPower } from '../lib/format'
import { classifyAlgorithm, hardwareImage, hardwareProfile } from '../lib/hardware'
import { SANDBOX_MINERS } from '../lib/sandbox'
import { useAuthStore } from '../stores/auth'

export function MyMinersPage() {
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  return sandboxActive ? <SandboxMyMinersPage /> : <RealMyMinersPage />
}

interface RealMinerSummary {
  id: string
  name: string
  sku_name: string
  sku_hardware_class?: string
  sku_reference_hardware?: string
  sku_image_url?: string
  status: string
  algorithm: string
  reward_asset: string
  effective_hashrate_ths: string
  uptime_pct: string
  days_remaining?: number
  is_sandbox?: boolean
  bonus_hashrate_ths?: string
  base_hashrate_ths?: string
}

function RealMyMinersPage() {
  const navigate = useNavigate()
  const minersQuery = useQuery({
    queryKey: ['my-miners'],
    queryFn: () => api.get<RealMinerSummary[]>('/miners/mine/'),
  })
  const miners = minersQuery.data ?? []
  const totalHashrate = miners.reduce((sum, miner) => sum + Number(miner.effective_hashrate_ths), 0)
  const avgUptime = miners.length ? miners.reduce((sum, miner) => sum + Number(miner.uptime_pct), 0) / miners.length : 0

  return (
    <div className="space-y-6">
      <SectionHeading title="My miners"><Button onClick={() => navigate('/marketplace')} icon={<IconChip />}>Rent another</Button></SectionHeading>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Total hashrate" value={formatHashrate(totalHashrate)} sub={`${miners.length} contract${miners.length === 1 ? '' : 's'}`} icon={<IconBolt />} tone="info" />
        <StatCard label="Active contracts" value={miners.filter((miner) => miner.status === 'active').length} sub="Provisioned on fleet capacity" />
        <StatCard label="Avg uptime" value={formatPercent(avgUptime, 1)} sub="Across your contracts" />
        <StatCard label="Realised earnings" value="See Earnings" sub="Settled accruals, not lifetime mocks" tone="success" />
      </div>
      {minersQuery.isLoading ? <Card><p className="text-sm text-text-secondary">Loading your contracts…</p></Card> : null}
      {minersQuery.error ? <Card><p className="text-sm text-danger-400">{String(minersQuery.error)}</p></Card> : null}
      {!minersQuery.isLoading && !minersQuery.error && miners.length === 0 ? <EmptyState title="No miners yet" icon={<IconBolt />} action={<Button onClick={() => navigate('/marketplace')} icon={<IconArrowRight />}>Browse the marketplace</Button>}>No provisioned contracts. Nothing simulated is shown.</EmptyState> : (
        <ul className="grid gap-5 lg:grid-cols-2">{miners.map((miner) => {
          const remaining = miner.days_remaining ?? 0
          const profile = hardwareProfile(miner.sku_hardware_class)
          return (
            <Card as="li" key={miner.id} className="flex flex-col">
              <div className="flex items-start gap-3">
                <img
                  src={hardwareImage(miner.sku_hardware_class, miner.sku_image_url)}
                  alt={`${miner.sku_name} hardware`}
                  className="size-16 shrink-0 rounded-lg border border-border-subtle bg-surface-2 object-cover"
                  loading="lazy"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="truncate text-base font-semibold">{miner.name || miner.sku_name}</h2>
                    <Badge tone="info">{profile.label}</Badge>
                  </div>
                  <p className="mt-0.5 text-xs text-text-muted">{miner.sku_name} · {miner.algorithm} · rewards in {miner.reward_asset}</p>
                  {miner.sku_reference_hardware ? <p className="mt-1 text-xs text-text-secondary">Modelled on {miner.sku_reference_hardware}</p> : null}
                </div>
                <Badge tone={miner.status === 'active' ? 'success' : 'neutral'}>{miner.status}</Badge>
              </div>
              <dl className="mt-4 grid grid-cols-3 gap-3 border-y border-border-subtle py-4">
                <div><dt className="text-xs text-text-muted">Hashrate</dt><dd className="mt-0.5 text-sm font-semibold">{formatHashrate(miner.effective_hashrate_ths)}</dd></div>
                <div><dt className="text-xs text-text-muted">Uptime</dt><dd className="mt-0.5 text-sm font-semibold">{formatPercent(miner.uptime_pct, 1)}</dd></div>
                <div><dt className="text-xs text-text-muted">Remaining</dt><dd className="mt-0.5 text-sm font-semibold">{remaining} days</dd></div>
              </dl>
              <div className="mt-auto flex gap-2 pt-5"><Button className="flex-1" onClick={() => navigate(`/miners/${miner.id}`)} icon={<IconChip />}>Manage</Button></div>
            </Card>
          )
        })}</ul>
      )}
    </div>
  )
}

function SandboxMyMinersPage() {
  const navigate = useNavigate()
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const miners = SANDBOX_MINERS

  const totalHashrate = miners.reduce((sum, miner) => sum + Number.parseFloat(miner.effective_hashrate_ths), 0)
  const totalPower = miners.reduce((sum, miner) => sum + Number.parseFloat(miner.effective_power_w), 0)
  const totalModules = miners.reduce((sum, miner) => sum + miner.installed_modules.length, 0)
  const totalNet = miners.reduce((sum, miner) => sum + Number.parseFloat(miner.lifetime_net_reward), 0)

  return (
    <div className="space-y-6">
      <SectionHeading title="My miners">
        <Button onClick={() => navigate('/marketplace')} icon={<IconChip />}>
          Rent another
        </Button>
      </SectionHeading>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Total hashrate" value={formatHashrate(totalHashrate)} sub={`${miners.length} contract${miners.length === 1 ? '' : 's'}`} icon={<IconBolt />} tone="info" />
        <StatCard label="Total power" value={formatPower(totalPower)} sub="Metered at facility tariff" />
        <StatCard label="Upgrades fitted" value={totalModules} sub="Modules persist for the contract term" />
        <StatCard
          label="Lifetime net"
          value={formatCrypto(totalNet, miners[0]?.reward_asset)}
          sub="After electricity and platform fee"
          tone="success"
        />
      </div>

      {miners.length === 0 ? (
        <EmptyState
          title="No miners yet"
          icon={<IconBolt />}
          action={
            <Button onClick={() => navigate('/marketplace')} icon={<IconArrowRight />}>
              Browse the marketplace
            </Button>
          }
        >
          Rent hashrate on hardware we operate. Every contract maps to measured capacity, and capacity remaining is
          shown before you commit.
        </EmptyState>
      ) : (
        <ul className="grid gap-5 lg:grid-cols-2">
          {miners.map((miner) => {
            const remaining = miner.days_remaining ?? 0
            const termTotal = Math.max(remaining + 30, 1)
            const bonus = Number.parseFloat(miner.bonus_hashrate_ths)
            const base = Number.parseFloat(miner.base_hashrate_ths)
            const upgradePct = base > 0 ? (bonus / base) * 100 : 0
            const hardwareClass = classifyAlgorithm(miner.algorithm)
            const profile = hardwareProfile(hardwareClass)

            return (
              <Card as="li" key={miner.id} className="flex flex-col">
                <div className="flex items-start gap-3">
                  <img
                    src={hardwareImage(hardwareClass, miner.sku.image_url)}
                    alt={`${miner.sku.name} hardware`}
                    className="size-16 shrink-0 rounded-lg border border-border-subtle bg-surface-2 object-cover"
                    loading="lazy"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="truncate text-base font-semibold text-text-primary">
                        {miner.name || miner.sku.name}
                      </h2>
                      <Badge tone="info">{profile.label}</Badge>
                    </div>
                    <p className="mt-0.5 text-xs text-text-muted">
                      {miner.sku.name} · {miner.algorithm} · rewards in {miner.reward_asset.symbol}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1.5">
                    <Badge tone={miner.status === 'active' ? 'success' : 'neutral'}>{miner.status}</Badge>
                    {miner.is_sandbox || sandboxActive ? <Badge tone="warning">Simulated</Badge> : null}
                  </div>
                </div>

                <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 border-y border-border-subtle py-4 sm:grid-cols-4">
                  <div>
                    <dt className="text-xs text-text-muted">Hashrate</dt>
                    <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">
                      {formatHashrate(miner.effective_hashrate_ths)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-text-muted">Power</dt>
                    <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">
                      {formatPower(miner.effective_power_w)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-text-muted">Uptime</dt>
                    <dd className="tabular mt-0.5 text-sm font-semibold text-text-primary">
                      {formatPercent(miner.uptime_pct, 1)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-text-muted">Net earned</dt>
                    <dd className="tabular mt-0.5 text-sm font-semibold text-accent-400">
                      {formatCrypto(miner.lifetime_net_reward, miner.reward_asset)}
                    </dd>
                  </div>
                </dl>

                <div className="mt-4 space-y-3">
                  <div>
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-text-muted">Upgrade headroom used</span>
                      <span className="tabular text-text-secondary">+{upgradePct.toFixed(0)}% over base</span>
                    </div>
                    <div className="mt-1.5">
                      <ProgressBar value={Math.min(upgradePct, 100)} tone={upgradePct > 60 ? 'warning' : 'success'} />
                    </div>
                  </div>

                  <div>
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-text-muted">Term remaining</span>
                      <span className="tabular text-text-secondary">{remaining > 0 ? `${remaining} days` : 'Ended'}</span>
                    </div>
                    <div className="mt-1.5">
                      <ProgressBar value={(remaining / termTotal) * 100} tone={remaining < 7 ? 'warning' : 'success'} />
                    </div>
                  </div>
                </div>

                {miner.installed_modules.length > 0 ? (
                  <div className="mt-4 flex flex-wrap gap-1.5">
                    {miner.installed_modules.map((entry) => (
                      <Badge key={entry.id} tone="info">
                        {entry.module.name}
                        {entry.quantity > 1 ? ` ×${entry.quantity}` : ''}
                      </Badge>
                    ))}
                  </div>
                ) : null}

                <div className="mt-auto flex gap-2 pt-5">
                  <Button className="flex-1" onClick={() => navigate(`/miners/${miner.id}`)} icon={<IconChip />}>
                    Manage &amp; upgrade
                  </Button>
                </div>
              </Card>
            )
          })}
        </ul>
      )}
    </div>
  )
}
