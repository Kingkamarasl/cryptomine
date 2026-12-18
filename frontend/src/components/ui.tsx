/** Shared UI primitives. */
import type { ButtonHTMLAttributes, ReactNode } from 'react'

import { cn } from '../lib/cn'
import { IconAlert, IconCheck, IconClose, IconFlask, IconInfo } from './icons'

/* ------------------------------------------------------------------ Card */

export function Card({
  children,
  className,
  as: Tag = 'div',
}: {
  children: ReactNode
  className?: string
  as?: 'div' | 'section' | 'article' | 'li'
}) {
  return <Tag className={cn('card p-5', className)}>{children}</Tag>
}

export function CardHeader({
  title,
  subtitle,
  action,
  icon,
}: {
  title: ReactNode
  subtitle?: ReactNode
  action?: ReactNode
  icon?: ReactNode
}) {
  return (
    <div className="mb-4 flex items-start justify-between gap-4">
      <div className="flex items-start gap-3">
        {icon ? (
          <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-[1.15rem] text-accent-400">
            {icon}
          </span>
        ) : null}
        <div>
          <h2 className="text-base font-semibold text-text-primary">{title}</h2>
          {subtitle ? <p className="mt-0.5 text-sm text-text-secondary">{subtitle}</p> : null}
        </div>
      </div>
      {action}
    </div>
  )
}

/* ----------------------------------------------------------------- Badge */

export type Tone = 'neutral' | 'success' | 'info' | 'warning' | 'danger'

const TONE_CLASSES: Record<Tone, string> = {
  neutral: 'bg-surface-3 text-text-secondary border-border-strong',
  success: 'bg-accent-500/12 text-accent-400 border-accent-500/30',
  info: 'bg-info-500/12 text-info-400 border-info-500/30',
  warning: 'bg-warn-500/12 text-warn-400 border-warn-500/30',
  danger: 'bg-danger-500/12 text-danger-400 border-danger-500/30',
}

/**
 * Badges always pair colour with a text label or icon. Colour alone is not a
 * sufficient encoding for status.
 */
export function Badge({
  children,
  tone = 'neutral',
  icon,
  className,
}: {
  children: ReactNode
  tone?: Tone
  icon?: ReactNode
  className?: string
}) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap',
        TONE_CLASSES[tone],
        className,
      )}
    >
      {icon}
      {children}
    </span>
  )
}

/* ---------------------------------------------------------------- Button */

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger'

const BUTTON_VARIANT: Record<ButtonVariant, string> = {
  primary: 'btn-primary',
  secondary: 'btn-secondary',
  ghost: 'btn-ghost',
  danger: 'btn-danger',
}

export function Button({
  children,
  variant = 'primary',
  className,
  loading = false,
  icon,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  loading?: boolean
  icon?: ReactNode
}) {
  return (
    <button className={cn('btn', BUTTON_VARIANT[variant], className)} disabled={loading || props.disabled} {...props}>
      {loading ? <Spinner /> : icon}
      {children}
    </button>
  )
}

export function Spinner({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        'inline-block size-4 animate-spin rounded-full border-2 border-current border-t-transparent align-[-2px]',
        className,
      )}
      role="status"
      aria-label="Loading"
    />
  )
}

/* ----------------------------------------------------------------- Alert */

export function Alert({
  tone = 'info',
  title,
  children,
  onDismiss,
}: {
  tone?: Tone
  title?: ReactNode
  children?: ReactNode
  onDismiss?: () => void
}) {
  const icons: Record<Tone, ReactNode> = {
    neutral: <IconInfo />,
    info: <IconInfo />,
    success: <IconCheck />,
    warning: <IconAlert />,
    danger: <IconAlert />,
  }
  return (
    <div
      role={tone === 'danger' || tone === 'warning' ? 'alert' : 'status'}
      className={cn('flex items-start gap-3 rounded-lg border px-4 py-3 text-sm', TONE_CLASSES[tone])}
    >
      <span className="mt-0.5 text-base shrink-0">{icons[tone]}</span>
      <div className="min-w-0 flex-1">
        {title ? <p className="font-semibold">{title}</p> : null}
        {children ? <div className={cn(title ? 'mt-1' : '', 'text-text-secondary')}>{children}</div> : null}
      </div>
      {onDismiss ? (
        <button type="button" onClick={onDismiss} className="shrink-0 opacity-70 hover:opacity-100" aria-label="Dismiss">
          <IconClose />
        </button>
      ) : null}
    </div>
  )
}

/**
 * Persistent banner shown whenever the session is in explore mode.
 *
 * Simulated balances must be impossible to mistake for real funds, so this is
 * rendered at layout level rather than left to each page to remember.
 */
export function SandboxBanner({ onRegister }: { onRegister?: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-warn-500/25 bg-warn-500/10 px-4 py-2.5 text-sm text-warn-400 sm:px-6">
      <IconFlask className="text-base shrink-0" />
      <span className="min-w-0 flex-1">
        <strong className="font-semibold">Explore mode.</strong> Every figure shown is simulated. No account, no
        deposit and no identity data are required, and nothing here can be withdrawn.
      </span>
      {onRegister ? (
        <button type="button" onClick={onRegister} className="btn btn-secondary !py-1 !text-xs">
          Create a real account
        </button>
      ) : null}
    </div>
  )
}

/* ------------------------------------------------------------- Table */
export function Table({ children }: { children: ReactNode }) {
  return <table className="w-full table-fixed border collapse">{children}</table>
}

/* ------------------------------------------------------------- StatCard */

export function StatCard({
  label,
  value,
  sub,
  icon,
  tone = 'neutral',
}: {
  label: string
  value: ReactNode
  sub?: ReactNode
  icon?: ReactNode
  tone?: Tone
}) {
  return (
    <Card className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium tracking-wide text-text-muted uppercase">{label}</span>
        {icon ? <span className={cn('text-lg', TONE_CLASSES[tone].split(' ')[1])}>{icon}</span> : null}
      </div>
      <div>
        <div className="tabular text-2xl font-semibold text-text-primary">{value}</div>
        {sub ? <div className="mt-1 text-xs text-text-secondary">{sub}</div> : null}
      </div>
    </Card>
  )
}

/* ------------------------------------------------------------- Progress */

export function Steps({ steps, current }: { steps: string[]; current: number }) {
  return (
    <ol className="flex flex-wrap items-center gap-2" aria-label="Progress">
      {steps.map((label, index) => {
        const done = index < current
        const active = index === current
        return (
          <li key={label} className="flex items-center gap-2">
            <span
              aria-current={active ? 'step' : undefined}
              className={cn(
                'flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium',
                done && 'border-accent-500/40 bg-accent-500/10 text-accent-400',
                active && 'border-info-500/50 bg-info-500/12 text-info-400',
                !done && !active && 'border-border-subtle bg-surface-2 text-text-muted',
              )}
            >
              <span className="tabular">{done ? <IconCheck /> : index + 1}</span>
              {label}
            </span>
            {index < steps.length - 1 ? <span className="h-px w-4 bg-border-strong" aria-hidden="true" /> : null}
          </li>
        )
      })}
    </ol>
  )
}

export function ProgressBar({ value, tone = 'success' }: { value: number; tone?: Tone }) {
  const fill: Record<Tone, string> = {
    neutral: 'bg-text-muted',
    success: 'bg-accent-500',
    info: 'bg-info-500',
    warning: 'bg-warn-500',
    danger: 'bg-danger-500',
  }
  return (
    <div
      className="h-1.5 w-full overflow-hidden rounded-full bg-surface-3"
      role="progressbar"
      aria-valuenow={Math.round(value)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div className={cn('h-full rounded-full transition-[width] duration-500', fill[tone])} style={{ width: `${Math.min(Math.max(value, 0), 100)}%` }} />
    </div>
  )
}

/* ------------------------------------------------------------ EmptyState */

export function EmptyState({
  title,
  children,
  action,
  icon,
}: {
  title: string
  children?: ReactNode
  action?: ReactNode
  icon?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-border-strong bg-surface-1/50 px-6 py-12 text-center">
      {icon ? <span className="text-3xl text-text-muted">{icon}</span> : null}
      <div>
        <p className="font-semibold text-text-primary">{title}</p>
        {children ? <p className="mx-auto mt-1 max-w-md text-sm text-text-secondary">{children}</p> : null}
      </div>
      {action}
    </div>
  )
}

/* -------------------------------------------------------------- KeyValue */

export function KeyValue({ label, children, mono = false }: { label: string; children: ReactNode; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-border-subtle py-2 last:border-0">
      <dt className="shrink-0 text-sm text-text-secondary">{label}</dt>
      <dd className={cn('min-w-0 text-right text-sm text-text-primary', mono && 'font-mono text-xs')}>{children}</dd>
    </div>
  )
}

export function SectionHeading({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <h1 className="text-xl font-semibold tracking-tight text-text-primary sm:text-2xl">{title}</h1>
      {children}
    </div>
  )
}
