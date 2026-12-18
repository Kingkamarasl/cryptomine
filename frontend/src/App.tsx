/**
 * Route table and providers.
 *
 * Public marketing routes and the authenticated dashboard share nothing but the
 * design system, so they get separate layout trees. Explore mode reuses the
 * authenticated layout deliberately: the point of skipping the deposit is to see
 * the real product, not a marketing mock of it.
 */
import { QueryClientProvider } from '@tanstack/react-query'
import { lazy, Suspense, useEffect } from 'react'
import type { ReactNode } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'

import { AppLayout } from './components/AppLayout'
const DashboardPage = lazy(() => import('./pages/Dashboard').then((module) => ({ default: module.DashboardPage })))
const EarningsPage = lazy(() => import('./pages/Earnings').then((module) => ({ default: module.EarningsPage })))
const CalculatorPage = lazy(() => import('./pages/Calculator').then((module) => ({ default: module.CalculatorPage })))
const CheckoutPage = lazy(() => import('./pages/Checkout').then((module) => ({ default: module.CheckoutPage })))
import { LandingPage } from './pages/Landing'
import { LoginPage } from './pages/Login'
const MarketplacePage = lazy(() => import('./pages/Marketplace').then((module) => ({ default: module.MarketplacePage })))
const MinerDetailPage = lazy(() => import('./pages/MinerDetail').then((module) => ({ default: module.MinerDetailPage })))
const MyMinersPage = lazy(() => import('./pages/MyMiners').then((module) => ({ default: module.MyMinersPage })))
import { NotFoundPage } from './pages/NotFound'
import { OnboardingPage } from './pages/Onboarding'
const PasswordResetPage = lazy(() => import('./pages/PasswordReset').then((module) => ({ default: module.PasswordResetPage })))
const CpanelPage = lazy(() => import('./pages/Cpanel').then((module) => ({ default: module.CpanelPage })))
const AdminDashboardPage = lazy(() => import('./pages/AdminDashboard').then((module) => ({ default: module.AdminDashboardPage })))
const UsersPage = lazy(() => import('./pages/UsersPage').then((module) => ({ default: module.UsersPage })))
import { RegisterPage } from './pages/Register'
import { SkuDetailPage } from './pages/SkuDetail'
import { VerifyPage } from './pages/Verify'
const WalletPage = lazy(() => import('./pages/Wallet').then((module) => ({ default: module.WalletPage })))
import { queryClient } from './lib/queryClient'
import { useAuthStore } from './stores/auth'

function SessionLoading() {
  return (
    <div className="flex min-h-svh items-center justify-center bg-surface-0 text-sm text-text-secondary">Loading…</div>
  )
}

/**
 * Gate for the authenticated layout. Waits for session restore to finish
 * (instead of rendering real pages that fire 401s), allows explore mode, and
 * sends guests to login. Server-side permissions remain the authority; this
 * is defence-in-depth and honest UX, not the security boundary.
 */
function RequireSession({ children }: { children: ReactNode }) {
  const restored = useAuthStore((state) => state.restored)
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const user = useAuthStore((state) => state.user)
  if (sandboxActive) return <>{children}</>
  if (!restored) return <SessionLoading />
  if (!user) return <Navigate to="/login" replace />
  return <>{children}</>
}

/** Staff gate for /cpanel, evaluated only after the session has resolved. */
function RequireStaff({ children }: { children: ReactNode }) {
  const restored = useAuthStore((state) => state.restored)
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const user = useAuthStore((state) => state.user)
  if (sandboxActive) return <Navigate to="/dashboard" replace />
  if (!restored) return <SessionLoading />
  if (!user?.is_staff && !user?.is_superuser) return <Navigate to="/dashboard" replace />
  return <>{children}</>
}

export default function App() {

  const restoreSession = useAuthStore((state) => state.restoreSession)

  // Rehydrates a persisted JWT on load. Runs once; the store guards re-entry so
  // StrictMode's double-invoke in development cannot race two refresh calls.
  useEffect(() => {
    void restoreSession()
  }, [restoreSession])

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Suspense fallback={<div className="flex min-h-svh items-center justify-center bg-surface-0 text-sm text-text-secondary">Loading…</div>}>
        <Routes>
          <Route path="/" element={<LandingPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/forgot-password" element={<PasswordResetPage />} />
          <Route path="/reset-password" element={<PasswordResetPage />} />
          <Route path="/onboarding" element={<OnboardingPage />} />

          <Route element={<RequireSession><AppLayout /></RequireSession>}>
            <Route path="/dashboard" element={<DashboardPage />} />
            <Route path="/marketplace" element={<MarketplacePage />} />
            <Route path="/marketplace/:skuUuid" element={<SkuDetailPage />} />
            <Route path="/checkout/:skuUuid" element={<CheckoutPage />} />
            <Route path="/miners" element={<MyMinersPage />} />
            <Route path="/miners/:minerUuid" element={<MinerDetailPage />} />
            <Route path="/wallet" element={<WalletPage />} />
            <Route path="/earnings" element={<EarningsPage />} />
            <Route path="/calculator" element={<CalculatorPage />} />
            <Route path="/verify" element={<VerifyPage />} />
            <Route path="/cpanel" element={<RequireStaff><CpanelPage /></RequireStaff>} />
            <Route path="/admin-dashboard" element={<RequireStaff><AdminDashboardPage /></RequireStaff>} />
            <Route path="/users" element={<RequireStaff><UsersPage /></RequireStaff>} />
          </Route>

          <Route path="*" element={<NotFoundPage />} />
        </Routes>
        </Suspense>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
