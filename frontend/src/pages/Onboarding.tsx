/**
 * Tiered onboarding wizard.
 *
 * The design rule behind this flow: **every step is skippable, and every step
 * says exactly what skipping costs you.** Registration used to be a wall -
 * deposit, then documents, then you could look around. That loses most visitors
 * and collects personal data before there is any legal need for it.
 *
 * Instead the account starts at tier 0, the user can go straight to the
 * dashboard, and each step is presented when it is actually needed:
 *
 *   email/phone  -> unlocks small deposits and renting
 *   identity     -> unlocks withdrawals (tier 2 CDD, required by AMLR)
 *   deposit      -> never a precondition for anything except having funds
 *
 * Data minimisation is the reason, not just conversion: under GDPR Art. 5(1)(c)
 * we should not hold an identity document for a user who only ever wanted to
 * look at the catalogue.
 */
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { IconArrowLeft, IconArrowRight, IconCheck, IconShield, IconWallet } from '../components/icons'
import { Alert, Badge, Button, Card, Steps } from '../components/ui'
import { ApiError } from '../lib/api'
import { authApi } from '../lib/endpoints'
import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import { useAuthStore } from '../stores/auth'

const STEP_LABELS = ['Account', 'Contact', 'Identity', 'Deposit']

type Step = 0 | 1 | 2 | 3

export function OnboardingPage() {
  const navigate = useNavigate()
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const setUser = useAuthStore((state) => state.setUser)
  const { data: meta } = usePlatformMeta()
  const platform = meta ?? FALLBACK_META

  const [step, setStep] = useState<Step>(0)
  const [phone, setPhone] = useState('')
  const [code, setCode] = useState('')
  const [codeSent, setCodeSent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [depositChoice, setDepositChoice] = useState<'now' | 'later'>('later')

  const { data: onboarding, refetch } = useQuery({
    queryKey: ['onboarding-state'],
    queryFn: () => authApi.onboarding(),
    // Explore mode has no session, so there is nothing to fetch.
    enabled: !sandboxActive,
    staleTime: 10_000,
  })

  const emailVerified = onboarding?.email_verified ?? false
  const phoneVerified = onboarding?.phone_verified ?? false
  const tier = onboarding?.tier ?? 0

  // Step 1 exists to verify contact details. Once both are done, the effective
  // wizard position advances without synchronously setting state inside an effect.
  const effectiveStep: Step = step === 1 && emailVerified && phoneVerified ? 2 : step

  function next() {
    setStep((current) => Math.min(current + 1, 3) as Step)
  }
  function back() {
    setStep((current) => Math.max(current - 1, 0) as Step)
  }
  function finish() {
    navigate('/dashboard')
  }

  async function sendCode() {
    setBusy(true)
    setError(null)
    try {
      await authApi.sendPhoneCode(phone)
      setCodeSent(true)
      setNotice('Code sent. It expires in 10 minutes.')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not send the code.')
    } finally {
      setBusy(false)
    }
  }

  async function verifyCode() {
    setBusy(true)
    setError(null)
    try {
      const user = await authApi.verifyPhone(code)
      setUser(user)
      await refetch()
      setNotice('Phone verified.')
      setStep(2)
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'That code was not accepted.')
    } finally {
      setBusy(false)
    }
  }

  async function resendEmail() {
    setBusy(true)
    setError(null)
    try {
      await authApi.sendEmailVerification()
      setNotice('A new confirmation link is on its way.')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not send the email.')
    } finally {
      setBusy(false)
    }
  }

  const tier1 = platform.onboarding.tier_limits.find((entry) => entry.tier === 1)
  const tier2 = platform.onboarding.tier_limits.find((entry) => entry.tier === 2)

  return (
    <div className="min-h-svh bg-surface-0 px-4 py-10">
      <div className="mx-auto w-full max-w-3xl">
        <div className="mb-8 flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Set up your account</h1>
            <p className="mt-1.5 text-sm text-text-secondary">
              Every step can be skipped. Come back to any of them from the Verification page.
            </p>
          </div>
          <Button variant="ghost" onClick={finish} icon={<IconArrowRight />}>
            Skip to dashboard
          </Button>
        </div>

        <div className="mb-8">
          <Steps steps={STEP_LABELS} current={step} />
        </div>

        {error ? (
          <div className="mb-6">
            <Alert tone="danger" onDismiss={() => setError(null)}>
              {error}
            </Alert>
          </div>
        ) : null}
        {notice ? (
          <div className="mb-6">
            <Alert tone="success" onDismiss={() => setNotice(null)}>
              {notice}
            </Alert>
          </div>
        ) : null}

        {effectiveStep === 0 ? (
          <Card className="p-6 sm:p-8">
            <Badge tone={sandboxActive ? 'warning' : 'success'}>
              {sandboxActive ? 'Explore session' : `Tier ${tier}`}
            </Badge>
            <h2 className="mt-4 text-xl font-semibold">
              {sandboxActive ? 'You are browsing in explore mode' : 'Your account is created'}
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-text-secondary">
              {sandboxActive
                ? 'No email, no deposit and no identity data has been collected. The dashboard runs on simulated numbers so you can see exactly how a rental, an upgrade and an epoch settlement work.'
                : 'You can go straight to the dashboard now. The steps ahead only matter when you want to deposit, rent or withdraw.'}
            </p>

            {!sandboxActive && !emailVerified ? (
              <div className="mt-5">
                <Alert tone="info" title="Confirm your email">
                  A confirmation link was sent when you registered. It is what moves your account
                  from pending to active.{' '}
                  <button type="button" className="underline" onClick={resendEmail} disabled={busy}>
                    Resend it
                  </button>
                </Alert>
              </div>
            ) : null}

            <ul className="mt-6 space-y-2.5 text-sm">
              {[
                { label: 'Browse the miner catalogue and upgrade tree', unlocked: true },
                { label: 'Rent a miner', unlocked: !sandboxActive && tier >= 1, detail: 'Tier 1+' },
                {
                  label: `Deposit up to €${(tier1?.deposit_cap_eur ?? 1000).toLocaleString('en-GB')}`,
                  unlocked: !sandboxActive && tier >= 1,
                  detail: 'After contact verification',
                },
                { label: 'Withdraw funds', unlocked: false, detail: 'Requires identity verification' },
              ].map((item) => (
                <li key={item.label} className="flex items-start gap-3">
                  <span
                    className={
                      item.unlocked
                        ? 'mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-accent-500/15 text-accent-400'
                        : 'mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-surface-3 text-text-muted'
                    }
                  >
                    {item.unlocked ? <IconCheck /> : <IconShield />}
                  </span>
                  <span className="text-text-secondary">
                    {item.label}
                    {item.detail ? <span className="ml-2 text-xs text-text-muted">{item.detail}</span> : null}
                  </span>
                </li>
              ))}
            </ul>

            <div className="mt-8 flex flex-wrap gap-3">
              <Button onClick={next} icon={<IconArrowRight />}>
                Continue
              </Button>
              <Button variant="secondary" onClick={finish}>
                Go to dashboard
              </Button>
            </div>
          </Card>
        ) : null}

        {effectiveStep === 1 ? (
          <Card className="p-6 sm:p-8">
            <Badge tone="info">Unlocks deposits and renting</Badge>
            <h2 className="mt-4 text-xl font-semibold">Verify your contact details</h2>
            <p className="mt-3 text-sm leading-relaxed text-text-secondary">
              A verified email and phone number move you to tier 1, which allows deposits up to €
              {(tier1?.deposit_cap_eur ?? 1000).toLocaleString('en-GB')} and renting a miner.
              Withdrawals still require identity verification.
            </p>

            <div className="mt-6 space-y-4">
              <div className="flex items-center justify-between gap-4 rounded-lg border border-border-subtle bg-surface-2/50 px-4 py-3">
                <span className="text-sm text-text-secondary">Email address</span>
                {emailVerified ? (
                  <Badge tone="success" icon={<IconCheck />}>
                    Verified
                  </Badge>
                ) : (
                  <Badge tone="warning">Pending</Badge>
                )}
              </div>

              <div>
                <label htmlFor="phone" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Mobile number
                </label>
                <input
                  id="phone"
                  type="tel"
                  className="input"
                  placeholder="+353851234567"
                  value={phone}
                  disabled={phoneVerified || busy}
                  onChange={(event) => setPhone(event.target.value)}
                />
                <p className="mt-1.5 text-xs text-text-muted">E.164 format, including country code.</p>
              </div>

              {codeSent && !phoneVerified ? (
                <div>
                  <label htmlFor="code" className="mb-1.5 block text-sm font-medium text-text-secondary">
                    Verification code
                  </label>
                  <input
                    id="code"
                    inputMode="numeric"
                    maxLength={6}
                    className="input font-mono tracking-[0.3em]"
                    value={code}
                    disabled={busy}
                    onChange={(event) => setCode(event.target.value.replace(/\D/g, ''))}
                    placeholder="000000"
                  />
                </div>
              ) : null}

              {phoneVerified ? (
                <Alert tone="success" title="Phone verified">
                  Contact verification is complete.
                </Alert>
              ) : null}
            </div>

            <div className="mt-8 flex flex-wrap gap-3">
              <Button variant="secondary" onClick={back} icon={<IconArrowLeft />} disabled={busy}>
                Back
              </Button>
              {phoneVerified ? (
                <Button onClick={next} icon={<IconArrowRight />}>
                  Continue
                </Button>
              ) : codeSent ? (
                <Button onClick={verifyCode} loading={busy} disabled={code.length !== 6}>
                  Verify and continue
                </Button>
              ) : (
                <Button onClick={sendCode} loading={busy} disabled={!phone.startsWith('+')}>
                  Send code
                </Button>
              )}
              <Button variant="ghost" onClick={next} disabled={busy}>
                Skip for now
              </Button>
            </div>
          </Card>
        ) : null}

        {effectiveStep === 2 ? (
          <Card className="p-6 sm:p-8">
            <Badge tone="warning">Required for withdrawals</Badge>
            <h2 className="mt-4 text-xl font-semibold">Identity verification</h2>
            <p className="mt-3 text-sm leading-relaxed text-text-secondary">
              This is customer due diligence, and it is a legal requirement before we can send funds
              out of the platform. It is not required to browse, or to deposit and rent within your
              tier 1 limit.
            </p>

            <div className="mt-6 grid gap-3 sm:grid-cols-2">
              {[
                { title: 'Identity document', body: 'Passport, national ID card, driving licence or residence permit.' },
                {
                  title: 'Liveness selfie',
                  body: 'A short selfie check matched against your document. The biometric template is never stored - only the match result.',
                },
                {
                  title: 'Review queue',
                  body: 'A human reviews your submission. Most cases are decided within one business day.',
                },
                {
                  title: 'Retention',
                  body: `Records are kept for ${platform.compliance.kyc_retention_years} years after the relationship ends, as AMLR requires. This overrides erasure requests, and we tell you so rather than quietly keeping them.`,
                },
              ].map((item) => (
                <div key={item.title} className="rounded-lg border border-border-subtle bg-surface-2/50 p-4">
                  <p className="text-sm font-medium text-text-primary">{item.title}</p>
                  <p className="mt-1.5 text-xs leading-relaxed text-text-secondary">{item.body}</p>
                </div>
              ))}
            </div>

            {tier2 ? (
              <p className="mt-5 text-xs text-text-muted">
                Tier {tier2.tier} unlocks: withdrawals up to €
                {(tier2.single_withdraw_limit_eur ?? 0).toLocaleString('en-GB')} per transfer, and
                unlimited deposits.
              </p>
            ) : null}

            <div className="mt-8 flex flex-wrap gap-3">
              <Button variant="secondary" onClick={back} icon={<IconArrowLeft />}>
                Back
              </Button>
              <Button onClick={() => navigate('/verify')}>Start verification</Button>
              <Button variant="ghost" onClick={next}>
                Skip for now
              </Button>
            </div>
          </Card>
        ) : null}

        {effectiveStep === 3 ? (
          <Card className="p-6 sm:p-8">
            <Badge tone="neutral">Optional</Badge>
            <h2 className="mt-4 flex items-center gap-2 text-xl font-semibold">
              <IconWallet className="text-lg text-accent-400" /> Add funds
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-text-secondary">
              A deposit is not required to use the platform. You can rent from your balance whenever
              you add funds, and the catalogue stays fully browsable until then.
            </p>

            <div className="mt-6 space-y-3">
              {(
                [
                  {
                    value: 'later',
                    title: 'Skip - explore first',
                    body: 'Go to the dashboard with no funds. Nothing is locked and you can deposit at any point.',
                  },
                  {
                    value: 'now',
                    title: 'Deposit crypto now',
                    body: 'We generate a dedicated deposit address for your account. BTC, ETH, USDT (ERC-20 and TRC-20), USDC and SOL are supported.',
                  },
                ] as const
              ).map((option) => (
                <label
                  key={option.value}
                  className={`flex cursor-pointer items-start gap-3 rounded-lg border p-4 transition-colors ${
                    depositChoice === option.value
                      ? 'border-accent-500/50 bg-accent-500/8'
                      : 'border-border-subtle bg-surface-2/50 hover:border-border-strong'
                  }`}
                >
                  <input
                    type="radio"
                    name="deposit"
                    className="mt-1 size-4 accent-accent-500"
                    checked={depositChoice === option.value}
                    onChange={() => setDepositChoice(option.value)}
                  />
                  <span>
                    <span className="block text-sm font-medium text-text-primary">{option.title}</span>
                    <span className="mt-1 block text-xs leading-relaxed text-text-secondary">{option.body}</span>
                  </span>
                </label>
              ))}
            </div>

            <div className="mt-5">
              <Alert tone="info">
                Deposit addresses are provisioned on first deposit rather than at registration, so
                the wallet step arrives with the custody milestone. Your account and tier are
                already live.
              </Alert>
            </div>

            <div className="mt-8 flex flex-wrap gap-3">
              <Button variant="secondary" onClick={back} icon={<IconArrowLeft />}>
                Back
              </Button>
              <Button onClick={finish} icon={<IconCheck />}>
                {depositChoice === 'now' ? 'Continue to wallet' : 'Finish'}
              </Button>
            </div>
          </Card>
        ) : null}

        <p className="mt-8 text-center text-xs text-text-muted">
          Need help?{' '}
          <Link to="/support" className="text-text-secondary hover:text-accent-400">
            Contact support
          </Link>
        </p>
      </div>
    </div>
  )
}
