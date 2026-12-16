/**
 * Application shell for the authenticated and explore-mode dashboards.
 *
 * The sidebar is the same in both modes; what changes is the badge in the
 * header and the banner above it. Keeping one shell means the explore path
 * shows the real product rather than a reduced preview, which is the whole
 * point of letting people in before they deposit.
 */
import { useState } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { clsx } from 'clsx'

import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import { selectKycTier, useAuthStore } from '../stores/auth'
import {
  IconBolt,
  IconCalculator,
  IconChart,
  IconChip,
  IconClose,
  IconDashboard,
  IconLogout,
  IconMenu,
  IconShield,
  IconWallet,
} from './icons'
import { Badge, SandboxBanner } from './ui'

const NAV = [
  { to: '/dashboard', label: 'Dashboard', icon: IconDashboard, end: true },
  { to: '/marketplace', label: 'Marketplace', icon: IconChip },
  { to: '/miners', label: 'My miners', icon: IconBolt },
  { to: '/wallet', label: 'Wallet', icon: IconWallet },
  { to: '/earnings', label: 'Earnings', icon: IconChart },
  { to: '/calculator', label: 'Calculator', icon: IconCalculator },
  { to: '/verify', label: 'Verification', icon: IconShield },
]

const TIER_LABELS = ['Explore', 'Basic', 'Verified', 'Enhanced']

export function AppLayout() {
  const [mobileOpen, setMobileOpen] = useState(false)
  const navigate = useNavigate()
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const user = useAuthStore((state) => state.user)
  const tier = useAuthStore(selectKycTier)
  const logout = useAuthStore((state) => state.logout)
  const { data } = usePlatformMeta()
  const meta = data ?? FALLBACK_META

  const identity = sandboxActive ? 'Explore session' : (user?.email ?? 'Signed in')

  const sidebar = (
    <nav className="flex h-full flex-col gap-1 p-4" aria-label="Main">
      <div className="mb-6 flex items-center gap-2.5 px-2">
        <span className="flex size-9 items-center justify-center rounded-lg bg-accent-500 text-lg font-bold text-[#04120c]">
          C
        </span>
        <span className="text-base font-semibold tracking-tight text-text-primary">{meta.platform.name}</span>
      </div>

      {NAV.map(({ to, label, icon: NavIcon, end }) => (
        <NavLink
          key={to}
          to={to}
          end={end}
          onClick={() => setMobileOpen(false)}
          className={({ isActive }) =>
            clsx(
              'flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
              isActive
                ? 'bg-accent-500/12 text-accent-400'
                : 'text-text-secondary hover:bg-surface-2 hover:text-text-primary',
            )
          }
        >
          <NavIcon className="text-lg" />
          {label}
        </NavLink>
      ))}

      {user && (user.is_staff || user.is_superuser) ? (
        <NavLink
          to="/cpanel"
          onClick={() => setMobileOpen(false)}
          className={({ isActive }) =>
            clsx(
              'flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
              isActive
                ? 'bg-accent-500/12 text-accent-400'
                : 'text-text-secondary hover:bg-surface-2 hover:text-text-primary',
            )
          }
        >
          <IconShield className="text-lg" />
          Control panel
        </NavLink>
      ) : null}

      <div className="mt-auto space-y-3 pt-6">
        {/* Rewards are variable by construction. Stating it in the shell, not
            buried in a tooltip, is the difference between a mining rental
            business and a yield promise. */}
        <div className="rounded-lg border border-border-subtle bg-surface-2 p-3 text-xs text-text-secondary">
          <p className="mb-1 flex items-center gap-1.5 font-medium text-text-primary">
            <IconChart /> Rewards vary
          </p>
          <p className="leading-relaxed">
            Payouts are a pro-rata share of what our own fleet actually mined each{' '}
            {Math.round(meta.mining.accrual_epoch_minutes / 60)}h epoch. No fixed yield is promised or implied.
          </p>
        </div>

        <button
          type="button"
          onClick={async () => {
            await logout()
            navigate('/')
          }}
          className="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium text-text-secondary transition-colors hover:bg-surface-2 hover:text-danger-400"
        >
          <IconLogout className="text-lg" />
          {sandboxActive ? 'Exit explore mode' : 'Sign out'}
        </button>
      </div>
    </nav>
  )

  return (
    <div className="flex min-h-svh flex-col bg-surface-0">
      {sandboxActive ? <SandboxBanner onRegister={() => navigate('/register')} /> : null}

      <header className="sticky top-0 z-30 flex items-center gap-4 border-b border-border-subtle bg-surface-0/90 px-4 py-3 backdrop-blur sm:px-6">
        <button
          type="button"
          className="btn btn-ghost !px-2 lg:hidden"
          onClick={() => setMobileOpen((open) => !open)}
          aria-label={mobileOpen ? 'Close menu' : 'Open menu'}
          aria-expanded={mobileOpen}
        >
          {mobileOpen ? <IconClose className="text-xl" /> : <IconMenu className="text-xl" />}
        </button>

        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-text-primary">{identity}</p>
          <p className="text-xs text-text-muted">
            {meta.platform.jurisdiction}
            {meta.platform.casp_regulator ? ` · ${meta.platform.casp_regulator}` : ''}
          </p>
        </div>

        <Badge tone={sandboxActive ? 'warning' : tier >= 2 ? 'success' : 'neutral'}>
          Tier {tier} · {TIER_LABELS[tier] ?? 'Explore'}
        </Badge>

        {!sandboxActive && tier < 2 ? (
          <button type="button" className="btn btn-primary !py-1.5 !text-xs" onClick={() => navigate('/verify')}>
            Verify identity
          </button>
        ) : null}
      </header>

      <div className="flex flex-1">
        <aside className="sticky top-[57px] hidden h-[calc(100svh-57px)] w-64 shrink-0 border-r border-border-subtle bg-surface-1 lg:block">
          {sidebar}
        </aside>

        {mobileOpen ? (
          <div className="fixed inset-0 z-40 lg:hidden">
            <button
              type="button"
              className="absolute inset-0 bg-black/60"
              onClick={() => setMobileOpen(false)}
              aria-label="Close menu"
            />
            <aside className="absolute inset-y-0 left-0 w-72 border-r border-border-subtle bg-surface-1">{sidebar}</aside>
          </div>
        ) : null}

        <main className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto w-full max-w-6xl">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
