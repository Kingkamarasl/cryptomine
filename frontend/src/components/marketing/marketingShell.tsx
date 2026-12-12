/**
 * Shared presentation pieces for the public/auth surfaces.
 *
 * These are layout and typography only - no auth or API behaviour lives here.
 * Keeping them in one place makes the sign-in and registration screens feel
 * like the same product while each page keeps its own form state and handlers.
 */
import type { ChangeEvent, ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { cn } from '../../lib/cn'
import { IconArrowLeft, IconArrowRight, IconChart, IconServer, IconShield } from '../icons'
import { Card } from '../ui'

/* --------------------------------------------------------------- AuthShell */

/**
 * Split-screen frame for sign-in and registration. The brand panel is hidden on
 * small screens so the form stays the first thing a phone user sees.
 */
export function AuthShell({
  title,
  subtitle,
  eyebrow,
  children,
  footer,
  wide = false,
  backTo = '/',
}: {
  title: string
  subtitle: ReactNode
  eyebrow?: ReactNode
  children: ReactNode
  footer?: ReactNode
  wide?: boolean
  backTo?: string
}) {
  return (
    <div className="relative min-h-svh overflow-hidden bg-surface-0">
      <div className="pointer-events-none absolute inset-0 bg-glow opacity-70" aria-hidden="true" />
      <div className="relative mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-8 sm:px-6 lg:min-h-svh lg:flex-row lg:items-stretch lg:gap-12 lg:py-12">
        <aside className="hidden lg:flex lg:w-5/12">
          <div className="relative flex w-full flex-col justify-between overflow-hidden rounded-2xl border border-border-subtle bg-surface-1 p-8 xl:p-10">
            <div className="absolute inset-0 bg-grid opacity-30" aria-hidden="true" />
            <div className="relative">
              <div className="flex items-center gap-2.5">
                <span className="flex size-9 items-center justify-center rounded-lg bg-accent-500 text-lg font-bold text-[#04120c]">
                  C
                </span>
                <span className="text-base font-semibold tracking-tight">CryptoMine</span>
              </div>

              <h2 className="mt-14 text-3xl leading-tight font-semibold tracking-tight text-text-primary xl:text-4xl">
                Hashrate you can verify.
              </h2>
              <p className="mt-4 max-w-sm text-sm leading-relaxed text-text-secondary">
                We own and operate the fleet. You rent a measured slice of it and share in what the hardware actually
                mines - with the inputs to that calculation published.
              </p>

              <ul className="mt-10 space-y-5">
                {[
                  {
                    icon: IconServer,
                    title: 'Fleet-backed contracts',
                    body: 'Capacity we own, power we meter, output we can account for.',
                  },
                  {
                    icon: IconChart,
                    title: 'Evidence every epoch',
                    body: 'Gross payout, costs deducted and the amount distributed.',
                  },
                  {
                    icon: IconShield,
                    title: 'No deposit to explore',
                    body: 'See the product first. Identity data is only asked for when needed.',
                  },
                ].map(({ icon: Icon, title: itemTitle, body }) => (
                  <li key={itemTitle} className="flex gap-3">
                    <span className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-accent-500/25 bg-accent-500/10 text-lg text-accent-400">
                      <Icon />
                    </span>
                    <span>
                      <span className="block text-sm font-medium text-text-primary">{itemTitle}</span>
                      <span className="mt-0.5 block text-xs leading-relaxed text-text-secondary">{body}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="relative mt-10 rounded-xl border border-warn-500/25 bg-warn-500/8 p-4">
              <p className="text-xs font-semibold tracking-wide text-warn-400 uppercase">Variable by design</p>
              <p className="mt-1.5 text-sm leading-relaxed text-text-secondary">
                Rewards move with difficulty, uptime and coin price. No fixed yield, and no guaranteed return.
              </p>
            </div>
          </div>
        </aside>

        <main className={cn('mx-auto flex w-full flex-col justify-center lg:mx-0 lg:w-7/12', wide ? 'max-w-xl' : 'max-w-md')}>
          <Link to={backTo} className="btn btn-ghost mb-6 !px-0 text-text-secondary">
            <IconArrowLeft className="text-lg" /> Back
          </Link>

          <Card className="border-border-strong/60 p-6 shadow-xl shadow-black/20 sm:p-8">
            {eyebrow ? <div className="mb-4">{eyebrow}</div> : null}
            <h1 className="text-2xl font-semibold tracking-tight text-text-primary sm:text-3xl">{title}</h1>
            <p className="mt-2 text-sm leading-relaxed text-text-secondary">{subtitle}</p>
            <div className="mt-6">{children}</div>
          </Card>

          {footer ? <div className="mt-6">{footer}</div> : null}
        </main>
      </div>
    </div>
  )
}

/* -------------------------------------------------------- MarketingSection */

export function MarketingSection({
  id,
  eyebrow,
  title,
  description,
  children,
  className,
}: {
  id?: string
  eyebrow?: string
  title: string
  description?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <section id={id} className={cn('border-b border-border-subtle', className)}>
      <div className="mx-auto w-full max-w-6xl px-4 py-16 sm:px-6 lg:py-20">
        <div className="max-w-3xl">
          {eyebrow ? <p className="text-xs font-semibold tracking-[0.2em] text-accent-400 uppercase">{eyebrow}</p> : null}
          <h2 className="mt-3 text-2xl font-semibold tracking-tight text-text-primary sm:text-3xl">{title}</h2>
          {description ? <p className="mt-3 text-base leading-relaxed text-text-secondary">{description}</p> : null}
        </div>
        <div className="mt-9">{children}</div>
      </div>
    </section>
  )
}

/* -------------------------------------------------------------------- Field */

/** Labeled input wrapper with a permanent hint and a single, clear error line. */
export function Field({
  id,
  label,
  optional = false,
  hint,
  error,
  trailing,
  children,
}: {
  id: string
  label: string
  optional?: boolean
  hint?: ReactNode
  error?: ReactNode
  trailing?: ReactNode
  children: ReactNode
}) {
  return (
    <div>
      <div className="mb-1.5 flex items-baseline justify-between gap-4">
        <label htmlFor={id} className="text-sm font-medium text-text-secondary">
          {label}
          {optional ? <span className="ml-1 text-text-muted">(optional)</span> : null}
        </label>
        {trailing ? <span className="shrink-0 text-xs text-text-muted">{trailing}</span> : null}
      </div>
      {children}
      {error ? (
        <p id={`${id}-error`} role="alert" className="mt-1.5 text-xs text-danger-400">
          {error}
        </p>
      ) : hint ? (
        <p id={`${id}-hint`} className="mt-1.5 text-xs leading-relaxed text-text-muted">
          {hint}
        </p>
      ) : null}
    </div>
  )
}

/* -------------------------------------------------------------- CheckboxRow */

export function CheckboxRow({
  checked,
  onCheckedChange,
  children,
  disabled = false,
  required = false,
  className,
}: {
  checked: boolean
  onCheckedChange: (checked: boolean) => void
  children: ReactNode
  disabled?: boolean
  required?: boolean
  className?: string
}) {
  function onChange(event: ChangeEvent<HTMLInputElement>) {
    onCheckedChange(event.target.checked)
  }

  return (
    <label
      className={cn(
        'flex cursor-pointer items-start gap-3 text-sm',
        disabled && 'cursor-not-allowed opacity-60',
        className,
      )}
    >
      <input
        type="checkbox"
        className="mt-0.5 size-4 shrink-0 accent-accent-500"
        checked={checked}
        disabled={disabled}
        required={required}
        onChange={onChange}
      />
      <span className="leading-relaxed text-text-secondary">{children}</span>
    </label>
  )
}

/* ------------------------------------------------------------- InlineLink */

/** Consistent inline action styling for the auth pages. */
export function InlineAction({
  children,
  onClick,
  className,
}: {
  children: ReactNode
  onClick: () => void
  className?: string
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn('font-medium text-accent-400 hover:underline', className)}
    >
      {children}
    </button>
  )
}

/** Small right-facing cue used after a primary action label. */
export function ActionArrow() {
  return <IconArrowRight className="text-base" />
}
