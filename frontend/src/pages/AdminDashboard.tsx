/** Admin dashboard: operational metrics shown as metric cards. */
import { useEffect, useState } from 'react'
import { Link, UseNav } from 'react-router-dom'
import { Card, StatCard, Badge } from '../components/ui'
import { IconShield, IconBolt, IconClock, IconCalendar, IconShield as IconShield2, IconWallet } from '../components/icons'

type MetricCard = {
  label: string
  value: string | number
  subtitle?: string
  icon: React.ReactElement
  tone?: 'success' | 'info' | 'warning' | 'neutral'
}

/** Simple mock data – in production these would be fetched from the Django
 *  /metrics endpoint or a dedicated API. */
const mockMetrics = {
  totalMiners: 42,
  activeMiners: 38,
  totalUsers: 1234,
  activeUsers: 987,
  kycCasesOpen: 23,
  pendingWithdrawals: 5,
  creditedDepositsUnswept: 12,
  failedWebhooks24h: 3,
}

/** AdminDashboard – a lightweight page that mimics the Django admin
 *  dashboard metric grid. */
export function AdminDashboardPage() {
  const [metrics, setMetrics] = useState(mockMetrics)

  // In a real deployment you would fetch JSON from the backend, e.g.:
  // fetch('/api/v1/dashboard-metrics/').then(r => r.json()).then(setMetrics)
  useEffect(() => {
    // placeholder – keep mock data
  }, [])

  const renderCard = (m: MetricCard) => (
    <StatCard
      label={m.label}
      value={typeof m.value === 'number' ? String(m.value) : m.value}
      subtitle={m.subtitle}
      icon={m.icon}
      tone={m.tone ?? 'info'}
    />
  )

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold tracking-tight">
        CryptoMine Admin Dashboard
      </h1>
      <p className="text-sm text-text-secondary">
        Operational overview – counts mirror the Django admin index.
      </p>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[
          { label: 'Miners', value: metrics.totalMiners, subtitle: 'Active / Total', icon: <IconBolt />, tone: 'info' },
          { label: 'Users', value: metrics.totalUsers, subtitle: 'Active / Total', icon: <IconWallet />, tone: 'info' },
          { label: 'KYC Cases', value: metrics.kycCasesOpen, subtitle: 'Open', icon: <IconShield2 />, tone: 'warning' },
          { label: 'Pending Withdrawals', value: metrics.pendingWithdrawals, subtitle: 'Awaiting approval', icon: <IconClock />, tone: 'warning' },
          { label: 'Credited Deposits', value: metrics.creditedDepositsUnswept, subtitle: 'Un‑swept', icon: <IconWallet />, tone: 'success' },
          { label: 'Failed Webhooks (24 h)', value: metrics.failedWebhooks24h, subtitle: 'Last day', icon: <IconShield />, tone: 'danger' },
        ].map(renderCard)}
      </div>

      <section className="mt-6">
        <h2 className="text-lg font-medium">Quick links</h2>
        <div className="grid gap-2">
          <Link to="/users" className="btn btn-secondary">
            Users dashboard
          </Link>
          <Link to="/cpanel" className="btn btn-secondary">
            Classic staff panel
          </Link>
        </div>
      </section>
    </div>
  )
}

/** Users page – a simple table of users (mock data). */
export function UsersPage() {
  // In production this would come from /api/v1/users/ or a Django view.
  const mockUsers = [
    { id: '1', email: 'alice@example.com', displayName: 'Alice', kycTier: 'Verified', country: 'US', joined: '2024-03-01', status: 'Active' },
    { id: '2', email: 'bob@example.com', displayName: 'Bob', kycTier: 'Basic', country: 'CA', joined: '2024-04-15', status: 'Active' },
    { id: '3', email: 'carol@example.com', displayName: 'Carol', kycTier: 'Enhanced', country: 'IE', joined: '2024-05-20', status: 'Suspended' },
    { id: '4', email: 'dave@example.com', displayName: 'Dave', kycTier: 'Verified', country: 'GB', joined: '2024-06-10', status: 'Active' },
    { id: '5', email: 'eve@example.com', displayName: 'Eve', kycTier: 'Basic', country: 'AU', joined: '2024-07-01', status: 'Active' },
  ]

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold tracking-tight">
        Users Overview
      </h1>
      <p className="text-sm text-text-secondary">
        Staff can view and search the customer base.
      </p>

      <table className="w-full table-fixed border collapse">
        <thead>
          <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
            <th scope="col" className="py-3 pr-4 font-medium">Email</th>
            <th scope="col" className="py-3 pr-4 font-medium">Display Name</th>
            <th scope="col" className="py-3 pr-4 font-medium">KYC Tier</th>
            <th scope="col" className="py-3 pr-4 font-medium">Country</th>
            <th scope="col" className="py-3 pr-4 text-right font-medium">Joined</th>
            <th scope="col" className="py-3 text-right font-medium">Status</th>
          </tr>
        </thead>
        <tbody>
          {mockUsers.map((u) => (
            <tr key={u.id} className="border-b border-border-subtle hover:bg-surface-2/50">
              <td className="py-3 pr-4">{u.email}</td>
              <td className="py-3 pr-4">{u.displayName}</td>
              <td className="py-3 pr-4">
                <Badge tone={u.kycTier === 'Verified' ? 'success' : u.kycTier === 'Enhanced' ? 'warning' : 'neutral'}>
                  {u.kycTier}
                </Badge>
              </td>
              <td className="py-3 pr-4">{u.country}</td>
              <td className="py-3 pr-4">{u.joined}</td>
              <td className="py-3 text-right">
                <Badge tone={u.status === 'Active' ? 'success' : 'danger'}>
                  {u.status}
                </Badge>
              </td>
            </tr>
          ))}
          {mockUsers.length === 0 ? (
            <tr>
              <td className="py-6 text-center text-text-secondary" colSpan={6}>
                No users found.
              </td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  )
}