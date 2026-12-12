import { useEffect, useRef, useState } from 'react'

import { ApiError } from '../../lib/api'
import { cpanelApi, type CpanelConfig, type ProviderConfig } from '../../lib/cpanel'
import { Alert, Badge, Button, Card, CardHeader } from '../ui'

export { TypedSettingEditor } from './PlatformSettingEditor'
export type { TypedSettingEditorProps } from './PlatformSettingEditor'

export interface ProviderSettingsPanelProps {
  onNotice?: (msg: string) => void
  onError?: (msg: string) => void
  isSuperuser: boolean
}

/**
 * The live config endpoint may also report whether the Fystack treasury
 * wallet and sweep task are configured. Those fields are not yet in the
 * shared `CpanelConfig` type, so extend it locally with optional fields.
 */
type ExtendedCpanelConfig = CpanelConfig & {
  custody: CpanelConfig['custody'] & {
    treasury_wallet_configured?: boolean
    sweep_task_configured?: boolean
  }
}

const LABEL_CLASS = 'mb-1.5 block text-sm font-medium text-text-secondary'

function errorText(cause: unknown, fallback: string): string {
  if (cause instanceof ApiError) {
    for (const [field, value] of Object.entries(cause.details)) {
      if (Array.isArray(value) && value.length > 0) {
        return `${field.replaceAll('_', ' ')}: ${String(value[0])}`
      }
      if (typeof value === 'string' && value) {
        return `${field.replaceAll('_', ' ')}: ${value}`
      }
    }
    return cause.message
  }
  if (cause instanceof Error) return cause.message
  return fallback
}

export function ProviderSettingsPanel({ onNotice, onError, isSuperuser }: ProviderSettingsPanelProps) {
  const [config, setConfig] = useState<ExtendedCpanelConfig | null>(null)
  const [providerCfg, setProviderCfg] = useState<ProviderConfig | null>(null)
  const [providerBusy, setProviderBusy] = useState(false)
  const [forbidden, setForbidden] = useState(false)
  const [reason, setReason] = useState('')

  const [smtpHost, setSmtpHost] = useState('')
  const [smtpPort, setSmtpPort] = useState('587')
  const [smtpUsername, setSmtpUsername] = useState('')
  const [smtpPassword, setSmtpPassword] = useState('')
  const [clearSmtpPassword, setClearSmtpPassword] = useState(false)
  const [smtpTls, setSmtpTls] = useState(true)
  const [smtpSsl, setSmtpSsl] = useState(false)
  const [providerEmailFrom, setProviderEmailFrom] = useState('')

  const [smsProvider, setSmsProvider] = useState('env')
  const [smsAccountId, setSmsAccountId] = useState('')
  const [smsSecret, setSmsSecret] = useState('')
  const [clearSmsSecret, setClearSmsSecret] = useState(false)
  const [smsFrom, setSmsFrom] = useState('')

  const [fyBaseUrl, setFyBaseUrl] = useState('')
  const [fyApiKey, setFyApiKey] = useState('')
  const [fyApiSecret, setFyApiSecret] = useState('')
  const [clearFyApiKey, setClearFyApiKey] = useState(false)
  const [clearFyApiSecret, setClearFyApiSecret] = useState(false)
  const [fyWebhookKey, setFyWebhookKey] = useState('')
  const [fyTreasury, setFyTreasury] = useState('')
  const [fySweep, setFySweep] = useState('')
  const [fyWalletType, setFyWalletType] = useState('')

  const [emailTestTo, setEmailTestTo] = useState('')
  const [smsTestPhone, setSmsTestPhone] = useState('')

  const onErrorRef = useRef(onError)

  useEffect(() => {
    onErrorRef.current = onError
  })

  function applyProviderConfig(cfg: ProviderConfig) {
    setProviderCfg(cfg)
    setSmtpHost(cfg.smtp_host)
    setSmtpPort(String(cfg.smtp_port))
    setSmtpUsername(cfg.smtp_username)
    setSmtpPassword('')
    setClearSmtpPassword(false)
    setSmtpTls(cfg.smtp_use_tls)
    setSmtpSsl(cfg.smtp_use_ssl)
    setProviderEmailFrom(cfg.email_from_address)
    setSmsProvider(cfg.sms_provider)
    setSmsAccountId(cfg.sms_account_id)
    setSmsSecret('')
    setClearSmsSecret(false)
    setSmsFrom(cfg.sms_from_number)
    setFyBaseUrl(cfg.fystack_base_url)
    setFyApiKey('')
    setFyApiSecret('')
    setClearFyApiKey(false)
    setClearFyApiSecret(false)
    setFyWebhookKey(cfg.fystack_webhook_public_key)
    setFyTreasury(cfg.fystack_treasury_wallet_id)
    setFySweep(cfg.fystack_sweep_task_id)
    setFyWalletType(cfg.fystack_user_wallet_type)
  }

  async function refreshConfig() {
    try {
      setConfig(await cpanelApi.config())
    } catch {
      // Keep the last known effective configuration if a refresh fails.
    }
  }

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const cfg = await cpanelApi.config()
        if (!cancelled) setConfig(cfg)
      } catch {
        // The providers fetch below is authoritative for superuser access;
        // effective-configuration cards simply show placeholders until then.
      }

      try {
        const prov = await cpanelApi.providers()
        if (!cancelled) applyProviderConfig(prov)
      } catch (cause) {
        if (cancelled) return
        if (cause instanceof ApiError && cause.status === 403) {
          setForbidden(true)
        } else {
          onErrorRef.current?.(errorText(cause, 'Could not load provider settings.'))
        }
      }
    }

    void load()
    return () => {
      cancelled = true
    }
    // Fetch config + providers once on mount; the error callback is accessed
    // via a ref so inline parent callbacks do not retrigger the fetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const disabled = !isSuperuser
  const trimmedReason = reason.trim()

  function requireReason(action: string): string | null {
    if (!trimmedReason) {
      onError?.(`A reason is required for ${action}.`)
      return null
    }
    return trimmedReason
  }

  async function saveEmailSettings() {
    const saveReason = requireReason('saving email provider settings')
    if (!saveReason) return
    setProviderBusy(true)
    try {
      const cfg = await cpanelApi.updateProviders({
        reason: saveReason,
        smtp_host: smtpHost,
        smtp_port: Number(smtpPort) || 587,
        smtp_username: smtpUsername,
        smtp_use_tls: smtpTls,
        smtp_use_ssl: smtpSsl,
        email_from_address: providerEmailFrom,
        ...(smtpPassword ? { smtp_password: smtpPassword } : {}),
        ...(clearSmtpPassword ? { clear_smtp_password: true } : {}),
      })
      applyProviderConfig(cfg)
      setReason('')
      void refreshConfig()
      onNotice?.('Email provider settings saved.')
    } catch (cause) {
      onError?.(errorText(cause, 'Could not save email provider settings.'))
    } finally {
      setProviderBusy(false)
    }
  }

  async function saveSmsSettings() {
    const saveReason = requireReason('saving SMS provider settings')
    if (!saveReason) return
    setProviderBusy(true)
    try {
      const cfg = await cpanelApi.updateProviders({
        reason: saveReason,
        sms_provider: smsProvider,
        sms_account_id: smsAccountId,
        sms_from_number: smsFrom,
        ...(smsSecret ? { sms_auth_secret: smsSecret } : {}),
        ...(clearSmsSecret ? { clear_sms_secret: true } : {}),
      })
      applyProviderConfig(cfg)
      setReason('')
      void refreshConfig()
      onNotice?.('SMS provider settings saved.')
    } catch (cause) {
      onError?.(errorText(cause, 'Could not save SMS provider settings.'))
    } finally {
      setProviderBusy(false)
    }
  }

  async function saveFystackSettings() {
    const saveReason = requireReason('saving Fystack settings')
    if (!saveReason) return
    setProviderBusy(true)
    try {
      const cfg = await cpanelApi.updateProviders({
        reason: saveReason,
        fystack_base_url: fyBaseUrl,
        fystack_treasury_wallet_id: fyTreasury,
        fystack_sweep_task_id: fySweep,
        fystack_webhook_public_key: fyWebhookKey,
        fystack_user_wallet_type: fyWalletType,
        ...(fyApiKey ? { fystack_api_key: fyApiKey } : {}),
        ...(fyApiSecret ? { fystack_api_secret: fyApiSecret } : {}),
        ...(clearFyApiKey ? { clear_fystack_api_key: true } : {}),
        ...(clearFyApiSecret ? { clear_fystack_api_secret: true } : {}),
      })
      applyProviderConfig(cfg)
      setReason('')
      void refreshConfig()
      onNotice?.('Fystack settings saved.')
    } catch (cause) {
      onError?.(errorText(cause, 'Could not save Fystack settings.'))
    } finally {
      setProviderBusy(false)
    }
  }

  async function sendTestEmail() {
    const testReason = requireReason('the test email')
    if (!testReason) return
    setProviderBusy(true)
    try {
      const res = await cpanelApi.testEmail({ to: emailTestTo, reason: testReason })
      setReason('')
      onNotice?.(`Test email sent via ${res.backend} to ${res.to}`)
    } catch (cause) {
      onError?.(errorText(cause, 'Test email failed.'))
    } finally {
      setProviderBusy(false)
    }
  }

  async function sendTestSms() {
    const testReason = requireReason('the test SMS')
    if (!testReason) return
    setProviderBusy(true)
    try {
      const res = await cpanelApi.testSms({ phone: smsTestPhone, reason: testReason })
      setReason('')
      onNotice?.(`Test SMS accepted via ${res.backend} to ${res.to}`)
    } catch (cause) {
      onError?.(errorText(cause, 'Test SMS failed.'))
    } finally {
      setProviderBusy(false)
    }
  }

  if (forbidden) {
    return (
      <div className="mt-6">
        <Alert tone="warning" title="Provider settings require a superuser account">
          Provider settings require a superuser account. Provider credentials are only available to superusers and
          are never displayed back.
        </Alert>
      </div>
    )
  }

  return (
    <div className="mt-6 space-y-4">
      <Card>
        <CardHeader title="Email & SMS" />
        <p className="text-sm leading-relaxed text-text-secondary">
          Manage the effective mail and SMS configuration here. Backend selection and sender identity are the settings
          above (<code>email.backend</code>, <code>email.from_address</code>, <code>sms.backend</code>,{' '}
          <code>sms.sender_id</code>); blank values fall back to the server environment. Provider credentials below
          are encrypted at rest, write-only, and never displayed back — leave a password field blank to keep the
          saved value.
        </p>

        <div className="mt-4 grid gap-3 text-sm sm:grid-cols-2">
          <div className="rounded-lg border border-border-subtle p-3">
            <p className="text-xs text-text-muted">Effective email backend</p>
            <p className="mt-1 break-all font-mono text-xs">{config?.email.backend ?? '—'}</p>
            <p className="mt-1 text-xs text-text-muted">From: {config?.email.from ?? '—'}</p>
            {config ? (
              <p className="mt-2">
                <Badge tone={config.email.configured ? 'success' : 'warning'}>
                  {config.email.configured ? 'Configured' : 'Not configured'}
                </Badge>
              </p>
            ) : null}
          </div>
          <div className="rounded-lg border border-border-subtle p-3">
            <p className="text-xs text-text-muted">Effective SMS backend</p>
            <p className="mt-1 break-all font-mono text-xs">{config?.sms.backend ?? '—'}</p>
            <p className="mt-1 text-xs text-text-muted">Sender: {config?.sms.sender ?? '—'}</p>
            {config ? (
              <p className="mt-2">
                <Badge tone={config.sms.configured ? 'success' : 'warning'}>
                  {config.sms.configured ? 'Configured' : 'Not configured'}
                </Badge>
              </p>
            ) : null}
          </div>
        </div>

        {config ? (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-text-secondary">
            <span className="text-text-muted">Custody:</span>
            <Badge tone={config.custody.api_key_configured ? 'success' : 'warning'}>
              API key {config.custody.api_key_configured ? 'configured' : 'not configured'}
            </Badge>
            <Badge tone={config.custody.api_secret_configured ? 'success' : 'warning'}>
              API secret {config.custody.api_secret_configured ? 'configured' : 'not configured'}
            </Badge>
            <Badge tone={config.custody.webhook_key_configured ? 'success' : 'warning'}>
              Webhook key {config.custody.webhook_key_configured ? 'configured' : 'not configured'}
            </Badge>
            {config.custody.treasury_wallet_configured !== undefined ? (
              <Badge tone={config.custody.treasury_wallet_configured ? 'success' : 'warning'}>
                Treasury wallet {config.custody.treasury_wallet_configured ? 'configured' : 'not configured'}
              </Badge>
            ) : null}
            {config.custody.sweep_task_configured !== undefined ? (
              <Badge tone={config.custody.sweep_task_configured ? 'success' : 'warning'}>
                Sweep task {config.custody.sweep_task_configured ? 'configured' : 'not configured'}
              </Badge>
            ) : null}
          </div>
        ) : null}

        <div className="mt-4 border-t border-border-subtle pt-4">
          <label htmlFor="provider-reason" className={LABEL_CLASS}>
            Reason for saving provider settings (recorded in the audit log)
          </label>
          <input
            id="provider-reason"
            className="input"
            type="text"
            value={reason}
            disabled={disabled}
            onChange={(event) => setReason(event.target.value)}
            placeholder="Reason for this change"
          />
          <p className="mt-1 text-xs text-text-muted">
            A reason is required for every save and test send below, and is recorded in the audit log.
          </p>
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader
            title="SMTP email provider"
            subtitle="Used when email.backend above resolves to SMTP. Password is stored encrypted and never shown back."
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <label>
              <span className={LABEL_CLASS}>SMTP host</span>
              <input
                id="provider-smtp-host"
                className="input"
                value={smtpHost}
                disabled={disabled}
                onChange={(event) => setSmtpHost(event.target.value)}
                placeholder="smtp.example.com"
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>SMTP port</span>
              <input
                id="provider-smtp-port"
                className="input"
                type="number"
                min="1"
                max="65535"
                value={smtpPort}
                disabled={disabled}
                onChange={(event) => setSmtpPort(event.target.value)}
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>SMTP username</span>
              <input
                id="provider-smtp-username"
                className="input"
                value={smtpUsername}
                disabled={disabled}
                onChange={(event) => setSmtpUsername(event.target.value)}
                autoComplete="off"
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>SMTP password</span>
              <input
                id="provider-smtp-password"
                className="input"
                type="password"
                value={smtpPassword}
                disabled={disabled}
                onChange={(event) => setSmtpPassword(event.target.value)}
                autoComplete="new-password"
                placeholder={providerCfg?.smtp_password_configured ? 'Saved — leave blank to keep' : 'Not set'}
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>From address</span>
              <input
                id="provider-email-from"
                className="input"
                type="email"
                value={providerEmailFrom}
                disabled={disabled}
                onChange={(event) => setProviderEmailFrom(event.target.value)}
                placeholder="no-reply@example.com"
              />
            </label>
            <div className="flex flex-col justify-end gap-2 pb-1">
              <label className="flex items-center gap-2 text-sm text-text-secondary">
                <input
                  type="checkbox"
                  className="size-4 accent-accent-500"
                  checked={smtpTls}
                  disabled={disabled}
                  onChange={(event) => setSmtpTls(event.target.checked)}
                />{' '}
                Use STARTTLS
              </label>
              <label className="flex items-center gap-2 text-sm text-text-secondary">
                <input
                  type="checkbox"
                  className="size-4 accent-accent-500"
                  checked={smtpSsl}
                  disabled={disabled}
                  onChange={(event) => setSmtpSsl(event.target.checked)}
                />{' '}
                Use implicit SSL
              </label>
              {providerCfg?.smtp_password_configured ? (
                <label className="flex items-center gap-2 text-sm text-danger-400">
                  <input
                    type="checkbox"
                    className="size-4 accent-danger-500"
                    checked={clearSmtpPassword}
                    disabled={disabled}
                    onChange={(event) => setClearSmtpPassword(event.target.checked)}
                  />{' '}
                  Clear saved SMTP password
                </label>
              ) : null}
            </div>
          </div>
          <div className="mt-3">
            <Button
              disabled={disabled || providerBusy || !trimmedReason}
              loading={providerBusy}
              onClick={() => void saveEmailSettings()}
            >
              Save email settings
            </Button>
          </div>
        </Card>

        <Card>
          <CardHeader
            title="SMS provider"
            subtitle="Twilio uses Account SID + Auth Token; Vonage uses API key + API secret. The secret is encrypted at rest and never shown back."
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <label>
              <span className={LABEL_CLASS}>Provider</span>
              <select
                id="provider-sms-provider"
                className="input"
                value={smsProvider}
                disabled={disabled}
                onChange={(event) => setSmsProvider(event.target.value)}
              >
                <option value="env">Server environment</option>
                <option value="twilio">Twilio</option>
                <option value="vonage">Vonage (Nexmo)</option>
                <option value="console">Console (development)</option>
                <option value="dummy">Dummy (tests)</option>
                <option value="unconfigured">Unconfigured (fail loudly)</option>
              </select>
            </label>
            <label>
              <span className={LABEL_CLASS}>From number / sender ID</span>
              <input
                id="provider-sms-from"
                className="input"
                value={smsFrom}
                disabled={disabled}
                onChange={(event) => setSmsFrom(event.target.value)}
                placeholder="+15551234567 or sender ID"
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>Account SID / API key</span>
              <input
                id="provider-sms-account"
                className="input"
                value={smsAccountId}
                disabled={disabled}
                onChange={(event) => setSmsAccountId(event.target.value)}
                autoComplete="off"
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>Auth token / API secret</span>
              <input
                id="provider-sms-secret"
                className="input"
                type="password"
                value={smsSecret}
                disabled={disabled}
                onChange={(event) => setSmsSecret(event.target.value)}
                autoComplete="new-password"
                placeholder={providerCfg?.sms_secret_configured ? 'Saved — leave blank to keep' : 'Not set'}
              />
            </label>
            {providerCfg?.sms_secret_configured ? (
              <label className="flex items-center gap-2 text-sm text-danger-400">
                <input
                  type="checkbox"
                  className="size-4 accent-danger-500"
                  checked={clearSmsSecret}
                  disabled={disabled}
                  onChange={(event) => setClearSmsSecret(event.target.checked)}
                />{' '}
                Clear saved SMS secret
              </label>
            ) : null}
          </div>
          <div className="mt-3">
            <Button
              disabled={disabled || providerBusy || !trimmedReason}
              loading={providerBusy}
              onClick={() => void saveSmsSettings()}
            >
              Save SMS settings
            </Button>
          </div>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader
            title="Fystack custody"
            subtitle="Custody API connection used for wallets, deposits and withdrawals. Blank fields fall back to server env; API key/secret are encrypted at rest and never shown back. The webhook public key is the Ed25519 key from Fystack (hex)."
          />
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <label>
              <span className={LABEL_CLASS}>API base URL</span>
              <input
                id="provider-fystack-base-url"
                className="input"
                value={fyBaseUrl}
                disabled={disabled}
                onChange={(event) => setFyBaseUrl(event.target.value)}
                placeholder="https://api.fystack.io/api/v1"
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>User wallet type</span>
              <input
                id="provider-fystack-wallet-type"
                className="input"
                value={fyWalletType}
                disabled={disabled}
                onChange={(event) => setFyWalletType(event.target.value)}
                placeholder="standard"
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>Treasury wallet ID (UUID)</span>
              <input
                id="provider-fystack-treasury"
                className="input font-mono text-xs"
                value={fyTreasury}
                disabled={disabled}
                onChange={(event) => setFyTreasury(event.target.value)}
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>API key</span>
              <input
                id="provider-fystack-api-key"
                className="input"
                type="password"
                value={fyApiKey}
                disabled={disabled}
                onChange={(event) => setFyApiKey(event.target.value)}
                autoComplete="new-password"
                placeholder={providerCfg?.fystack_api_key_configured ? 'Saved — leave blank to keep' : 'Not set'}
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>API secret</span>
              <input
                id="provider-fystack-api-secret"
                className="input"
                type="password"
                value={fyApiSecret}
                disabled={disabled}
                onChange={(event) => setFyApiSecret(event.target.value)}
                autoComplete="new-password"
                placeholder={providerCfg?.fystack_api_secret_configured ? 'Saved — leave blank to keep' : 'Not set'}
              />
            </label>
            <label>
              <span className={LABEL_CLASS}>Sweep task ID (UUID)</span>
              <input
                id="provider-fystack-sweep"
                className="input font-mono text-xs"
                value={fySweep}
                disabled={disabled}
                onChange={(event) => setFySweep(event.target.value)}
              />
            </label>
            <label className="sm:col-span-2 lg:col-span-3">
              <span className={LABEL_CLASS}>Webhook public key (Ed25519, hex)</span>
              <input
                id="provider-fystack-webhook-key"
                className="input font-mono text-xs"
                value={fyWebhookKey}
                disabled={disabled}
                onChange={(event) => setFyWebhookKey(event.target.value)}
              />
            </label>
            {providerCfg?.fystack_api_key_configured ? (
              <label className="flex items-center gap-2 text-sm text-danger-400">
                <input
                  type="checkbox"
                  className="size-4 accent-danger-500"
                  checked={clearFyApiKey}
                  disabled={disabled}
                  onChange={(event) => setClearFyApiKey(event.target.checked)}
                />{' '}
                Clear saved API key
              </label>
            ) : null}
            {providerCfg?.fystack_api_secret_configured ? (
              <label className="flex items-center gap-2 text-sm text-danger-400">
                <input
                  type="checkbox"
                  className="size-4 accent-danger-500"
                  checked={clearFyApiSecret}
                  disabled={disabled}
                  onChange={(event) => setClearFyApiSecret(event.target.checked)}
                />{' '}
                Clear saved API secret
              </label>
            ) : null}
          </div>
          <div className="mt-3">
            <Button
              disabled={disabled || providerBusy || !trimmedReason}
              loading={providerBusy}
              onClick={() => void saveFystackSettings()}
            >
              Save Fystack settings
            </Button>
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader title="Test sends" subtitle="Send a test message through the currently effective provider." />
        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-56 flex-1">
            <span className={LABEL_CLASS}>Test email address</span>
            <input
              id="cpanel-email-test-to"
              className="input"
              type="email"
              value={emailTestTo}
              disabled={disabled}
              onChange={(event) => setEmailTestTo(event.target.value)}
              placeholder="ops@example.com"
            />
          </label>
          <Button
            disabled={disabled || !emailTestTo.trim() || providerBusy || !trimmedReason}
            loading={providerBusy}
            onClick={() => void sendTestEmail()}
          >
            Send test email
          </Button>
          <label className="min-w-56 flex-1">
            <span className={LABEL_CLASS}>Test SMS number (E.164)</span>
            <input
              id="cpanel-sms-test-phone"
              className="input"
              value={smsTestPhone}
              disabled={disabled}
              onChange={(event) => setSmsTestPhone(event.target.value)}
              placeholder="+353851234567"
            />
          </label>
          <Button
            disabled={disabled || !smsTestPhone.trim() || providerBusy || !trimmedReason}
            loading={providerBusy}
            onClick={() => void sendTestSms()}
          >
            Send test SMS
          </Button>
        </div>
        {!isSuperuser ? <p className="mt-2 text-xs text-text-muted">Test sends require a superuser account.</p> : null}
      </Card>
    </div>
  )
}
