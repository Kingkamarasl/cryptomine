/**
 * Registration.
 *
 * The deposit is offered, never required. `skipDeposit` defaults to true so the
 * path of least resistance is exploring the product; the account is created at
 * tier 0 and identity verification is a separate step the user reaches when they
 * actually need it.
 *
 * The accepted terms versions are fetched from the API rather than hardcoded:
 * recording acceptance of a version the user was never shown would make the
 * consent record worthless as evidence.
 */
import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'

import { AuthShell } from '../components/marketing/marketingShell'
import { Alert, Badge, Button } from '../components/ui'
import { ApiError } from '../lib/api'
import { FALLBACK_COUNTRIES } from '../lib/countries'
import { authApi } from '../lib/endpoints'
import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import { useAuthStore } from '../stores/auth'

export function RegisterPage() {
  const navigate = useNavigate()
  const register = useAuthStore((state) => state.register)
  const startExploring = useAuthStore((state) => state.startExploring)
  const { data } = usePlatformMeta()
  const meta = data ?? FALLBACK_META

  const { data: legal } = useQuery({
    queryKey: ['legal-versions'],
    queryFn: () => authApi.legalVersions(),
    staleTime: Infinity,
  })
  const tosVersion = legal?.tos_version ?? ''
  const privacyVersion = legal?.privacy_version ?? ''

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [firstName, setFirstName] = useState('')
  const [lastName, setLastName] = useState('')
  const [country, setCountry] = useState('IE')
  const [referral, setReferral] = useState('')
  const [skipDeposit, setSkipDeposit] = useState(true)
  const [marketing, setMarketing] = useState(false)
  const [acceptedTos, setAcceptedTos] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<{ message: string; requestId?: string; field?: string } | null>(null)

  const restricted = meta.compliance.restricted_countries.includes(country)
  // Global ISO list from /meta/ (falls back to the bundled dataset until it
  // loads); sanctioned jurisdictions are shown disabled, not hidden.
  const countryOptions = meta.countries?.length ? meta.countries : FALLBACK_COUNTRIES
  const restrictedCountries = new Set(meta.compliance.restricted_countries)
  const passwordTooShort = password.length > 0 && password.length < 10
  const mismatch = confirm.length > 0 && confirm !== password
  const versionsLoaded = Boolean(tosVersion && privacyVersion)

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (password !== confirm || !acceptedTos || restricted || !versionsLoaded) return

    setPending(true)
    setError(null)
    try {
      await register({
        email,
        password,
        password_confirm: confirm,
        first_name: firstName,
        last_name: lastName,
        country_of_residence: country,
        marketing_consent: marketing,
        tos_version: tosVersion,
        privacy_version: privacyVersion,
        ...(referral ? { referral_code: referral.toUpperCase() } : {}),
      })
      navigate(skipDeposit ? '/onboarding' : '/wallet')
    } catch (cause) {
      if (cause instanceof ApiError) {
        setError({
          message: cause.message,
          requestId: cause.requestId,
          field: cause.fieldError('email') ?? cause.fieldError('password') ?? undefined,
        })
      } else {
        setError({ message: 'Registration failed. Please try again.' })
      }
    } finally {
      setPending(false)
    }
  }

  return (
    <AuthShell
      wide
      title="Create your account"
      eyebrow={<Badge tone="info">Step 1 of 3</Badge>}
      subtitle="An email address is all we need to start. Identity documents are collected later, and only if you want to withdraw. Rewards are variable and no fixed return is offered."
      footer={
        <p className="text-center text-sm text-text-secondary">
          Already registered?{' '}
          <Link to="/login" className="font-medium text-accent-400 hover:underline">
            Sign in
          </Link>
        </p>
      }
    >

          {error ? (
            <div className="mb-5">
              <Alert tone="danger" title={error.field ?? 'Could not create the account'}>
                {error.message}
                {error.requestId ? (
                  <span className="mt-1 block font-mono text-xs text-text-muted">request id: {error.requestId}</span>
                ) : null}
              </Alert>
            </div>
          ) : null}

          <form onSubmit={onSubmit} className="space-y-4" noValidate>
            <div>
              <label htmlFor="email" className="mb-1.5 block text-sm font-medium text-text-secondary">
                Email
              </label>
              <input
                id="email"
                type="email"
                required
                autoComplete="email"
                className="input"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@example.com"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="firstName" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  First name <span className="text-text-muted">(optional)</span>
                </label>
                <input
                  id="firstName"
                  className="input"
                  autoComplete="given-name"
                  value={firstName}
                  onChange={(event) => setFirstName(event.target.value)}
                />
              </div>
              <div>
                <label htmlFor="lastName" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Last name <span className="text-text-muted">(optional)</span>
                </label>
                <input
                  id="lastName"
                  className="input"
                  autoComplete="family-name"
                  value={lastName}
                  onChange={(event) => setLastName(event.target.value)}
                />
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="password" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Password
                </label>
                <input
                  id="password"
                  type="password"
                  required
                  minLength={10}
                  autoComplete="new-password"
                  className="input"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                />
                {passwordTooShort ? (
                  <p className="mt-1.5 text-xs text-warn-400">At least 10 characters.</p>
                ) : null}
              </div>
              <div>
                <label htmlFor="confirm" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Confirm password
                </label>
                <input
                  id="confirm"
                  type="password"
                  required
                  autoComplete="new-password"
                  className="input"
                  value={confirm}
                  onChange={(event) => setConfirm(event.target.value)}
                />
                {mismatch ? <p className="mt-1.5 text-xs text-danger-400">Passwords do not match.</p> : null}
              </div>
            </div>

            <div>
              <label htmlFor="country" className="mb-1.5 block text-sm font-medium text-text-secondary">
                Country of residence
              </label>
              <select
                id="country"
                className="input"
                value={country}
                onChange={(event) => setCountry(event.target.value)}
              >
                {countryOptions.map((entry) => (
                  <option key={entry.code} value={entry.code} disabled={restrictedCountries.has(entry.code)}>
                    {entry.name}
                    {restrictedCountries.has(entry.code) ? ' (restricted)' : ''}
                  </option>
                ))}
              </select>
              {/* Residence, not nationality, determines which regime applies. */}
              {restricted ? (
                <p className="mt-1.5 text-xs text-danger-400">
                  We are not authorised to provide this service to residents of {country}.
                </p>
              ) : null}
            </div>

            <div>
              <label htmlFor="referral" className="mb-1.5 block text-sm font-medium text-text-secondary">
                Referral code <span className="text-text-muted">(optional)</span>
              </label>
              <input
                id="referral"
                className="input font-mono uppercase"
                value={referral}
                onChange={(event) => setReferral(event.target.value)}
                placeholder="ABC12345"
                maxLength={16}
              />
            </div>

            <fieldset className="space-y-3 rounded-lg border border-border-subtle bg-surface-2/50 p-4">
              <legend className="px-1 text-xs font-medium tracking-wide text-text-muted uppercase">Deposit</legend>

              <label className="flex cursor-pointer items-start gap-3 text-sm">
                <input
                  type="checkbox"
                  className="mt-1 size-4 accent-accent-500"
                  checked={skipDeposit}
                  onChange={(event) => setSkipDeposit(event.target.checked)}
                />
                <span className="text-text-secondary">
                  <span className="font-medium text-text-primary">Skip the deposit for now.</span> Create the account at
                  tier 1 and add funds later. You can browse the catalogue and dashboard immediately.
                </span>
              </label>

              {!skipDeposit ? (
                <p className="pl-7 text-xs text-text-muted">
                  You will be taken to your deposit address after registering. Tier 1 caps deposits at €
                  {(meta.onboarding.tier_limits.find((t) => t.tier === 1)?.deposit_cap_eur ?? 1000).toLocaleString('en-GB')}
                  .
                </p>
              ) : null}
            </fieldset>

            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input
                type="checkbox"
                className="mt-1 size-4 accent-accent-500"
                checked={marketing}
                onChange={(event) => setMarketing(event.target.checked)}
              />
              <span className="text-text-secondary">
                Send me product updates. Withdrawable at any time, and withdrawing it does not affect your account.
              </span>
            </label>

            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input
                type="checkbox"
                className="mt-1 size-4 accent-accent-500"
                checked={acceptedTos}
                onChange={(event) => setAcceptedTos(event.target.checked)}
                required
              />
              <span className="text-text-secondary">
                I accept the terms of service (v{tosVersion || '…'}) and the privacy notice (v
                {privacyVersion || '…'}). I understand that mining rewards vary and that no fixed
                return is offered.
              </span>
            </label>

            <Button
              type="submit"
              className="w-full !py-3"
              loading={pending}
              disabled={
                password !== confirm || !acceptedTos || restricted || passwordTooShort || !versionsLoaded
              }
            >
              Create account
            </Button>
          </form>

          <div className="mt-6 border-t border-border-subtle pt-5 text-center">
            <p className="text-sm text-text-secondary">Not ready to register?</p>
            <button
              type="button"
              className="btn btn-ghost mt-2"
              onClick={() => {
                startExploring()
                navigate('/dashboard')
              }}
            >
              Explore the platform first
            </button>
          </div>
    </AuthShell>
  )
}
