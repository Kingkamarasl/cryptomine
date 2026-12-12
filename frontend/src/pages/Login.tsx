/** Sign-in with httpOnly session cookies and optional two-factor verification. */
import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { AuthShell } from '../components/marketing/marketingShell'
import { Alert, Badge, Button } from '../components/ui'
import { ApiError } from '../lib/api'
import { useAuthStore } from '../stores/auth'

export function LoginPage() {
  const navigate = useNavigate()
  const login = useAuthStore((state) => state.login)
  const pending = useAuthStore((state) => state.pending)

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [mfaCode, setMfaCode] = useState('')
  const [mfaRequired, setMfaRequired] = useState(false)
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(null)

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)
    try {
      const user = await login(email, password, mfaRequired ? mfaCode : undefined)
      if (user === null) {
        setMfaRequired(true)
        return
      }
      navigate('/dashboard')
    } catch (cause) {
      if (cause instanceof ApiError) {
        // Deliberately identical message for unknown email and wrong password:
        // distinguishing them turns this form into an account-enumeration oracle.
        setError({
          message:
            cause.status === 401
              ? 'Email or password is incorrect.'
              : cause.message,
          requestId: cause.requestId,
        })
      } else {
        setError({ message: 'Cannot reach the server. Is the API running on port 8000?' })
      }
    }
  }

  return (
    <AuthShell
      title="Sign in"
      eyebrow={<Badge tone={mfaRequired ? 'warning' : 'info'}>{mfaRequired ? 'Two-factor verification' : 'Welcome back'}</Badge>}
      subtitle={mfaRequired ? 'Enter the six-digit code from your authenticator app, or use a recovery code.' : 'Continue to your fleet-backed dashboard. Sessions are protected with secure cookies.'}
      footer={
        <p className="text-center text-sm text-text-secondary">
          No account?{' '}
          <Link to="/register" className="font-medium text-accent-400 hover:underline">
            Register
          </Link>{' '}
          or{' '}
          <button
            type="button"
            className="font-medium text-accent-400 hover:underline"
            onClick={() => {
              useAuthStore.getState().startExploring()
              navigate('/dashboard')
            }}
          >
            explore without one
          </button>
          .
        </p>
      }
    >
          {error ? (
            <div className="mb-5">
              <Alert tone="danger" title="Sign in failed">
                {error.message}
                {error.requestId ? (
                  <span className="mt-1 block font-mono text-xs text-text-muted">request id: {error.requestId}</span>
                ) : null}
              </Alert>
            </div>
          ) : null}

          <form onSubmit={onSubmit} className="space-y-4">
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
              />
            </div>

            <div>
              <div className="mb-1.5 flex items-baseline justify-between gap-4">
                <label htmlFor="password" className="text-sm font-medium text-text-secondary">
                  Password
                </label>
                <Link to="/forgot-password" className="text-xs text-text-muted hover:text-accent-400">
                  Forgot password?
                </Link>
              </div>
              <input
                id="password"
                type="password"
                required
                autoComplete="current-password"
                className="input"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </div>

            {mfaRequired ? (
              <div>
                <label htmlFor="mfa-code" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Two-factor code
                </label>
                <input
                  id="mfa-code"
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={12}
                  required
                  className="input font-mono tracking-[0.2em]"
                  value={mfaCode}
                  onChange={(event) => setMfaCode(event.target.value)}
                />
              </div>
            ) : null}

            <Button type="submit" className="w-full !py-3" loading={pending}>
              Sign in
            </Button>
          </form>
    </AuthShell>
  )
}
