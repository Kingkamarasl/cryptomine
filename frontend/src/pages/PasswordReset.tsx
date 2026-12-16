/**
 * Password reset request and confirmation.
 *
 * The request endpoint deliberately always returns 202, so the UI must not claim
 * that an account exists just because a reset email was requested. A reset link
 * carries a single-use token in the URL fragment (legacy query links are still
 * accepted and immediately scrubbed); confirming revokes every outstanding
 * session server-side.
 */
import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'

import { IconArrowLeft } from '../components/icons'
import { Alert, Button, Card } from '../components/ui'
import { ApiError } from '../lib/api'
import { authApi } from '../lib/endpoints'

/**
 * Extract the reset token from the URL fragment (`#token=…`, preferred: fragments
 * never reach server/proxy logs) or the legacy `?token=` query, then scrub the
 * address bar so the single-use secret never lingers in history or screenshots.
 * The token lives only in component state for this page mount.
 */
function readResetToken(): string {
  const fragment = new URLSearchParams(window.location.hash.replace(/^#/, ''))
  const fromFragment = fragment.get('token')
  if (fromFragment) return fromFragment
  return new URLSearchParams(window.location.search).get('token') ?? ''
}

export function PasswordResetPage() {
  const [token] = useState(readResetToken)

  useEffect(() => {
    if (token) {
      window.history.replaceState({}, '', window.location.pathname)
    }
  }, [token])

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function requestReset(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await authApi.requestPasswordReset(email)
      setMessage('If an account exists for that address, a reset link is on its way.')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not request a reset.')
    } finally {
      setBusy(false)
    }
  }

  async function confirmReset(event: FormEvent) {
    event.preventDefault()
    if (password !== confirm) {
      setError('Passwords do not match.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      await authApi.confirmPasswordReset(token, password)
      setMessage('Password reset. Every existing session has been signed out. Sign in again to continue.')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not reset the password.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-svh items-center justify-center bg-surface-0 px-4 py-12">
      <div className="w-full max-w-md">
        <Link to="/login" className="btn btn-ghost mb-6 !px-0 text-text-secondary">
          <IconArrowLeft className="text-lg" /> Back to sign in
        </Link>

        <Card className="p-6 sm:p-8">
          <h1 className="text-2xl font-semibold tracking-tight">{token ? 'Choose a new password' : 'Reset your password'}</h1>
          <p className="mt-2 text-sm leading-relaxed text-text-secondary">
            {token
              ? 'The link is single-use. Changing your password locks withdrawals for 24 hours.'
              : 'Enter the email address on your account. We will send a single-use link if the account exists.'}
          </p>

          {error ? (
            <div className="mt-5">
              <Alert tone="danger" title="Could not continue">{error}</Alert>
            </div>
          ) : null}
          {message ? (
            <div className="mt-5">
              <Alert tone="success" title="Done">{message}</Alert>
            </div>
          ) : null}

          {token ? (
            <form onSubmit={confirmReset} className="mt-6 space-y-4">
              <div>
                <label htmlFor="new-password" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  New password
                </label>
                <input
                  id="new-password"
                  type="password"
                  required
                  minLength={10}
                  autoComplete="new-password"
                  className="input"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                />
              </div>
              <div>
                <label htmlFor="confirm-password" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Confirm new password
                </label>
                <input
                  id="confirm-password"
                  type="password"
                  required
                  minLength={10}
                  autoComplete="new-password"
                  className="input"
                  value={confirm}
                  onChange={(event) => setConfirm(event.target.value)}
                />
              </div>
              <Button type="submit" className="w-full !py-3" loading={busy} disabled={password !== confirm}>
                Reset password
              </Button>
            </form>
          ) : (
            <form onSubmit={requestReset} className="mt-6 space-y-4">
              <div>
                <label htmlFor="reset-email" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Email
                </label>
                <input
                  id="reset-email"
                  type="email"
                  required
                  autoComplete="email"
                  className="input"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="you@example.com"
                />
              </div>
              <Button type="submit" className="w-full !py-3" loading={busy}>
                Send reset link
              </Button>
            </form>
          )}
        </Card>
      </div>
    </div>
  )
}
