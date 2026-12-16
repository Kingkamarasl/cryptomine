/** Cpanel shared primitives built on the shared UI components in ../ui. */
import type { ReactNode } from 'react'

import { Badge, Card, CardHeader, StatCard, type Tone } from '../ui'

export function CpanelSection({
  title,
  subtitle,
  action,
  children,
  className,
}: {
  title: string
  subtitle?: string
  action?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <Card className={className}>
      <CardHeader title={title} subtitle={subtitle} action={action} />
      {children}
    </Card>
  )
}

export function KpiTile({
  label,
  value,
  sub,
  icon,
  tone,
}: {
  label: string
  value: ReactNode
  sub?: ReactNode
  icon?: ReactNode
  tone?: Tone
}) {
  return <StatCard label={label} value={value} sub={sub} icon={icon} tone={tone} />
}

function toneForStatus(status: string): Tone {
  switch (status.toLowerCase()) {
    case 'active':
    case 'settled':
    case 'credited':
    case 'approved':
    case 'accepted':
    case 'success':
      return 'success'
    case 'submitted':
    case 'in_review':
    case 'provisioning':
    case 'confirmed':
      return 'info'
    case 'pending_approval':
    case 'info_requested':
    case 'paused':
    case 'suspended':
    case 'shortfall':
    case 'warning':
      return 'warning'
    case 'rejected':
    case 'failed':
    case 'terminated':
    case 'error':
    case 'critical':
      return 'danger'
    case 'expired':
    case 'draft':
    case 'unknown':
      return 'neutral'
    default:
      return 'neutral'
  }
}

export function StatusPill({ status }: { status: string }) {
  return (
    <Badge tone={toneForStatus(status)}>
      <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />
      {status}
    </Badge>
  )
}

export function SkeletonRows({ rows = 5 }: { rows?: number }) {
  return (
    <div role="status" aria-label="Loading" className="flex flex-col gap-2">
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="animate-pulse bg-surface-2 rounded h-10" />
      ))}
    </div>
  )
}

export function TrendBars({
  data,
  height = 56,
}: {
  data: { label: string; value: number }[]
  height?: number
}) {
  if (data.length === 0) {
    return null
  }

  const max = Math.max(...data.map((item) => item.value))
  const total = data.reduce((sum, item) => sum + item.value, 0)

  return (
    <div className="flex items-end gap-1" aria-label={`Trend total: ${total}`}>
      {data.map((item, index) => {
        const barHeight = max > 0 ? Math.max(4, (item.value / max) * height) : 4
        return (
          <div
            key={`${item.label}-${index}`}
            title={`${item.label}: ${item.value}`}
            className="bg-accent-500/70 rounded-sm w-full min-w-2 flex-1"
            style={{ height: barHeight }}
          />
        )
      })}
    </div>
  )
}
