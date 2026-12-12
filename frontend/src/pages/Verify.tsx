/**
 * Verification (KYC) page.
 *
 * States what each tier unlocks, what will be collected, and - unusually for
 * this kind of page - how long it will be kept and why an erasure request may be
 * refused. That disclosure is not decorative: AMLR retention overrides GDPR
 * erasure for CDD records, and telling the customer after they ask is worse than
 * telling them before they submit a passport.
 *
 * Review decisions are never reachable from here. A customer must not be able to
 * approve their own case, so the approve/reject actions live only in the
 * backoffice.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { IconCheck, IconClock, IconShield } from '../components/icons'
import { Alert, Badge, Button, Card, CardHeader, KeyValue, SectionHeading, Steps } from '../components/ui'
import { ApiError } from '../lib/api'
import { FALLBACK_COUNTRIES } from '../lib/countries'
import { kycApi, type KycCase, type SubmitCasePayload } from '../lib/endpoints'
import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import { selectKycTier, useAuthStore } from '../stores/auth'

const DOCUMENT_TYPES = [
  { value: 'passport', label: 'Passport' },
  { value: 'national_id', label: 'National identity card' },
  { value: 'driving_licence', label: 'Driving licence' },
  { value: 'residence_permit', label: 'Residence permit' },
  { value: 'utility_bill', label: 'Utility bill (proof of address)' },
  { value: 'bank_statement', label: 'Bank statement (proof of address)' },
]

const REQUIREMENTS = [
  'All four corners visible, no glare across the photo',
  'Document valid - expired documents are rejected',
  'File under 10 MB, JPG/PNG/WEBP/HEIC/PDF accepted',
  'Name must match the name on your account',
]

const STATUS_TONE: Record<string, 'neutral' | 'success' | 'info' | 'warning' | 'danger'> = {
  submitted: 'info',
  in_review: 'info',
  info_requested: 'warning',
  approved: 'success',
  rejected: 'danger',
  expired: 'warning',
  draft: 'neutral',
  not_started: 'neutral',
  cancelled: 'neutral',
}

export function VerifyPage() {
  const queryClient = useQueryClient()
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const tier = useAuthStore(selectKycTier)
  const { data: meta } = usePlatformMeta()
  const platform = meta ?? FALLBACK_META
  // Global ISO list from /meta/ (bundled fallback until it loads).
  const countryOptions = platform.countries?.length ? platform.countries : FALLBACK_COUNTRIES

  const { data: status, isLoading } = useQuery({
    queryKey: ['kyc-status'],
    queryFn: () => kycApi.status(),
    enabled: !sandboxActive,
  })
  const { data: consents } = useQuery({
    queryKey: ['kyc-consents'],
    queryFn: () => kycApi.consents(),
    enabled: !sandboxActive,
  })

  const [form, setForm] = useState({
    legal_name: '',
    date_of_birth: '',
    nationality: 'IE',
    country_of_residence: 'IE',
    address_line1: '',
    address_line2: '',
    city: '',
    postcode: '',
  })
  const [docType, setDocType] = useState('passport')
  const [docFile, setDocFile] = useState<File | null>(null)
  const [docNumber, setDocNumber] = useState('')
  const [selfie, setSelfie] = useState<File | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const activeCase = status?.active_case ?? null
  const approvedCase = status?.approved_case ?? null
  // Uploads target whichever case exists; a rejected case is resubmitted rather
  // than duplicated, so it remains a valid upload target.
  const workingCase: KycCase | null = activeCase ?? approvedCase

  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: ['kyc-status'] })
    void queryClient.invalidateQueries({ queryKey: ['kyc-consents'] })
  }

  const submitCase = useMutation({
    mutationFn: (payload: SubmitCasePayload) => kycApi.submitCase(payload),
    onSuccess: () => {
      setNotice('Submitted for review. A person will assess it, usually within one business day.')
      setError(null)
      invalidate()
    },
    onError: (cause) => setError(cause instanceof ApiError ? cause.message : 'Submission failed.'),
  })

  const uploadDocument = useMutation({
    mutationFn: () =>
      kycApi.uploadDocument(
        workingCase!.id,
        { document_type: docType, document_number: docNumber },
        docFile!,
      ),
    onSuccess: () => {
      setNotice('Document uploaded.')
      setError(null)
      setDocFile(null)
      setDocNumber('')
      invalidate()
    },
    onError: (cause) => setError(cause instanceof ApiError ? cause.message : 'Upload failed.'),
  })

  const uploadSelfie = useMutation({
    mutationFn: () => kycApi.uploadSelfie(workingCase!.id, selfie!),
    onSuccess: () => {
      setNotice('Selfie uploaded and queued for matching.')
      setError(null)
      setSelfie(null)
      invalidate()
    },
    onError: (cause) => setError(cause instanceof ApiError ? cause.message : 'Upload failed.'),
  })

  const withdrawConsent = useMutation({
    mutationFn: (purpose: string) => kycApi.withdrawConsent(purpose),
    onSuccess: () => {
      setNotice('Consent withdrawn.')
      invalidate()
    },
    onError: (cause) => setError(cause instanceof ApiError ? cause.message : 'Could not withdraw consent.'),
  })

  if (sandboxActive) {
    return (
      <div className="space-y-6">
        <SectionHeading title="Verification" />
        <Alert tone="warning" title="Explore mode collects nothing">
          You have not created an account, so no identity data has been requested or stored. That is
          the correct order under data minimisation: we collect identity documents when you need
          withdrawals, not when you are browsing.
        </Alert>
      </div>
    )
  }

  const effectiveTier = status?.tier ?? tier

  return (
    <div className="space-y-6">
      <SectionHeading title="Verification" />

      {error ? (
        <Alert tone="danger" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      ) : null}
      {notice ? (
        <Alert tone="success" onDismiss={() => setNotice(null)}>
          {notice}
        </Alert>
      ) : null}

      <Card>
        <CardHeader title="Where you are" subtitle="Tier determines what you can do, not what you can see" icon={<IconShield />} />
        <Steps steps={['Explore', 'Contact', 'Identity', 'Enhanced']} current={effectiveTier} />

        <dl className="mt-6">
          <KeyValue label="Current tier">
            <Badge tone={effectiveTier >= 2 ? 'success' : effectiveTier === 1 ? 'info' : 'neutral'}>
              Tier {effectiveTier}
            </Badge>
          </KeyValue>
          <KeyValue label="Email">{status?.email_verified ? 'Verified' : 'Pending'}</KeyValue>
          <KeyValue label="Phone">{status?.phone_verified ? 'Verified' : 'Pending'}</KeyValue>
          <KeyValue label="Can rent">{effectiveTier >= 1 ? 'Yes' : 'No - explore mode'}</KeyValue>
          <KeyValue label="Can withdraw">{status?.can_withdraw ? 'Yes' : 'No - identity verification required'}</KeyValue>
          <KeyValue label="Review method">Manual review by our compliance team</KeyValue>
          {status?.active_case ? (
            <KeyValue label="Case status">
              <Badge tone={STATUS_TONE[status.active_case.status] ?? 'neutral'}>
                {status.active_case.status.replace(/_/g, ' ')}
              </Badge>
            </KeyValue>
          ) : null}
        </dl>

        {status && status.next_tier && status.next_tier_requirements.length > 0 ? (
          <p className="mt-4 text-sm text-text-secondary">
            To reach tier {status.next_tier} ({status.next_tier_label}) you still need:{' '}
            <span className="text-text-primary">{status.next_tier_requirements.join(', ').replace(/_/g, ' ')}</span>.
          </p>
        ) : null}

        {isLoading ? <p className="mt-4 text-sm text-text-muted">Loading your verification state…</p> : null}
      </Card>

      {activeCase?.status === 'rejected' ? (
        <Alert tone="danger" title={`Rejected: ${activeCase.rejection_code || 'see details'}`}>
          {activeCase.rejection_reason || 'No reason was recorded.'} You can correct the issue and
          resubmit; this is attempt {activeCase.resubmission_count + 1}.
        </Alert>
      ) : null}
      {activeCase?.status === 'info_requested' ? (
        <Alert tone="warning" title="More information requested">
          A reviewer has asked for something specific. Check the document list below for what was
          rejected and upload a replacement.
        </Alert>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card>
            <CardHeader
              title="Your details"
              subtitle="Required for tier 2, which unlocks withdrawals"
              icon={<IconCheck />}
            />
            <form
              className="space-y-4"
              onSubmit={(event) => {
                event.preventDefault()
                submitCase.mutate({ tier: 2, ...form })
              }}
            >
              <div>
                <label htmlFor="legal_name" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Full legal name
                </label>
                <input
                  id="legal_name"
                  className="input"
                  required
                  value={form.legal_name}
                  onChange={(event) => setForm({ ...form, legal_name: event.target.value })}
                />
              </div>

              <div className="grid gap-4 sm:grid-cols-3">
                <div>
                  <label htmlFor="dob" className="mb-1.5 block text-sm font-medium text-text-secondary">
                    Date of birth
                  </label>
                  <input
                    id="dob"
                    type="date"
                    className="input"
                    required
                    value={form.date_of_birth}
                    onChange={(event) => setForm({ ...form, date_of_birth: event.target.value })}
                  />
                </div>
                <div>
                  <label htmlFor="nationality" className="mb-1.5 block text-sm font-medium text-text-secondary">
                    Nationality
                  </label>
                  <select
                    id="nationality"
                    className="input"
                    value={form.nationality}
                    onChange={(event) => setForm({ ...form, nationality: event.target.value })}
                  >
                    {countryOptions.map((entry) => (
                      <option key={entry.code} value={entry.code}>
                        {entry.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="residence" className="mb-1.5 block text-sm font-medium text-text-secondary">
                    Residence
                  </label>
                  <select
                    id="residence"
                    className="input"
                    value={form.country_of_residence}
                    onChange={(event) => setForm({ ...form, country_of_residence: event.target.value })}
                  >
                    {countryOptions.map((entry) => (
                      <option key={entry.code} value={entry.code}>
                        {entry.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label htmlFor="addr1" className="mb-1.5 block text-sm font-medium text-text-secondary">
                    Address
                  </label>
                  <input
                    id="addr1"
                    className="input"
                    value={form.address_line1}
                    onChange={(event) => setForm({ ...form, address_line1: event.target.value })}
                  />
                </div>
                <div>
                  <label htmlFor="city" className="mb-1.5 block text-sm font-medium text-text-secondary">
                    City
                  </label>
                  <input
                    id="city"
                    className="input"
                    value={form.city}
                    onChange={(event) => setForm({ ...form, city: event.target.value })}
                  />
                </div>
              </div>

              <Button type="submit" loading={submitCase.isPending} icon={<IconShield />}>
                {activeCase ? 'Resubmit for review' : 'Submit for review'}
              </Button>
            </form>
          </Card>

          <Card>
            <CardHeader
              title="Documents"
              subtitle={
                workingCase
                  ? 'Uploaded to your case. Each file is retained under the AMLR schedule below.'
                  : 'Submit your details first, then upload documents to the case.'
              }
            />

            {workingCase ? (
              <>
                <form
                  className="space-y-4"
                  onSubmit={(event) => {
                    event.preventDefault()
                    if (docFile) uploadDocument.mutate()
                  }}
                >
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <label htmlFor="docType" className="mb-1.5 block text-sm font-medium text-text-secondary">
                        Document type
                      </label>
                      <select
                        id="docType"
                        className="input"
                        value={docType}
                        onChange={(event) => setDocType(event.target.value)}
                      >
                        {DOCUMENT_TYPES.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor="docNumber" className="mb-1.5 block text-sm font-medium text-text-secondary">
                        Document number <span className="text-text-muted">(optional)</span>
                      </label>
                      <input
                        id="docNumber"
                        className="input font-mono"
                        value={docNumber}
                        onChange={(event) => setDocNumber(event.target.value)}
                        autoComplete="off"
                      />
                    </div>
                  </div>

                  <FileInput id="docFile" label="Document image" file={docFile} onChange={setDocFile} />

                  <Button type="submit" variant="secondary" loading={uploadDocument.isPending} disabled={!docFile}>
                    Upload document
                  </Button>
                </form>

                <div className="mt-6 border-t border-border-subtle pt-5">
                  <form
                    onSubmit={(event) => {
                      event.preventDefault()
                      if (selfie) uploadSelfie.mutate()
                    }}
                  >
                    <FileInput id="selfie" label="Liveness selfie" file={selfie} onChange={setSelfie} accept="image/*" />
                    <Button type="submit" variant="secondary" className="mt-3" loading={uploadSelfie.isPending} disabled={!selfie}>
                      Upload selfie
                    </Button>
                    <p className="mt-2 text-xs leading-relaxed text-text-muted">
                      Only the match result is stored, never a biometric template. That is enforced
                      by a database constraint, not by convention.
                    </p>
                  </form>
                </div>

                {workingCase.documents.length > 0 ? (
                  <ul className="mt-6 divide-y divide-border-subtle border-t border-border-subtle">
                    {workingCase.documents.map((document) => (
                      <li key={document.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                        <div>
                          <p className="text-sm font-medium text-text-primary">
                            {document.document_type.replace(/_/g, ' ')}
                          </p>
                          {document.rejection_reason ? (
                            <p className="mt-0.5 text-xs text-danger-400">{document.rejection_reason}</p>
                          ) : null}
                        </div>
                        <Badge tone={STATUS_TONE[document.status] ?? 'neutral'}>{document.status}</Badge>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </>
            ) : (
              <p className="text-sm text-text-secondary">
                Submit your details above to open a verification case. Documents attach to the case,
                so it has to exist first.
              </p>
            )}
          </Card>
        </div>

        <div className="space-y-6">
          <Card>
            <CardHeader title="What happens next" icon={<IconClock />} />
            <ol className="space-y-3 text-sm text-text-secondary">
              {[
                'Your submission enters the manual review queue.',
                'A reviewer checks the document and runs sanctions and PEP screening.',
                'You are approved, or asked for one specific correction.',
                'Your tier updates immediately and withdrawals unlock.',
              ].map((text, index) => (
                <li key={text} className="flex gap-3">
                  <span className="tabular flex size-6 shrink-0 items-center justify-center rounded-full border border-border-strong bg-surface-2 text-xs font-semibold text-text-primary">
                    {index + 1}
                  </span>
                  <span className="pt-0.5">{text}</span>
                </li>
              ))}
            </ol>
            {activeCase?.review_due_at ? (
              <p className="mt-4 text-xs text-text-muted">
                Review target: {new Date(activeCase.review_due_at).toLocaleString('en-GB')}
              </p>
            ) : null}
          </Card>

          <Card>
            <CardHeader title="Retention and your rights" />
            <p className="text-sm leading-relaxed text-text-secondary">
              Identity documents and liveness results are retained for{' '}
              <strong className="text-text-primary">{status?.retention_years ?? platform.compliance.kyc_retention_years} years</strong>{' '}
              after the business relationship ends. This is required by EU anti-money-laundering
              regulation.
            </p>
            <p className="mt-3 text-sm leading-relaxed text-text-secondary">
              You can request erasure at any time. We will delete everything we are permitted to
              delete - profile data, marketing consent, analytics - and we will tell you in writing
              which records we must keep and the legal basis for keeping them. We do not silently
              refuse.
            </p>
          </Card>

          {consents && consents.length > 0 ? (
            <Card>
              <CardHeader title="Your consents" subtitle="Withdrawal is recorded, not deleted" />
              <ul className="space-y-3">
                {consents.map((consent) => {
                  const withdrawable = consent.purpose === 'marketing' || consent.purpose === 'analytics'
                  return (
                    <li key={consent.id} className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="text-sm font-medium text-text-primary">
                          {consent.purpose.replace(/_/g, ' ')}
                        </p>
                        <p className="mt-0.5 text-xs text-text-muted">
                          Basis: {consent.legal_basis.replace(/_/g, ' ')} ·{' '}
                          {consent.granted ? 'granted' : 'withdrawn'}
                        </p>
                      </div>
                      {withdrawable && consent.granted ? (
                        <Button
                          variant="ghost"
                          className="!px-2 !py-1 !text-xs"
                          loading={withdrawConsent.isPending}
                          onClick={() => withdrawConsent.mutate(consent.purpose)}
                        >
                          Withdraw
                        </Button>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
              <p className="mt-4 text-xs leading-relaxed text-text-muted">
                Identity verification and AML monitoring rest on a legal obligation, not consent, so
                they cannot be withdrawn here. Requesting erasure is still your right, and we will
                answer in writing.
              </p>
            </Card>
          ) : null}
        </div>
      </div>

      <Card>
        <CardHeader title="Document requirements" />
        <ul className="grid gap-2 sm:grid-cols-2">
          {REQUIREMENTS.map((requirement) => (
            <li key={requirement} className="flex gap-2.5 text-sm text-text-secondary">
              <span className="mt-0.5 text-accent-400">
                <IconCheck />
              </span>
              {requirement}
            </li>
          ))}
        </ul>
      </Card>
    </div>
  )
}

function FileInput({
  id,
  label,
  file,
  onChange,
  accept = 'image/jpeg,image/png,image/webp,application/pdf',
}: {
  id: string
  label: string
  file: File | null
  onChange: (file: File | null) => void
  accept?: string
}) {
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-text-secondary">
        {label}
      </label>
      <label
        htmlFor={id}
        className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border-strong bg-surface-2/40 px-4 py-8 text-center transition-colors hover:border-accent-500/50"
      >
        <span className="text-xs text-text-muted">{file ? file.name : 'Click to choose a file'}</span>
        {file ? (
          <span className="tabular text-xs text-text-secondary">{(file.size / 1024 / 1024).toFixed(2)} MB</span>
        ) : (
          <span className="text-xs text-text-muted">JPG, PNG, WEBP or PDF · max 10 MB</span>
        )}
      </label>
      <input
        id={id}
        type="file"
        accept={accept}
        className="sr-only"
        onChange={(event) => onChange(event.target.files?.[0] ?? null)}
      />
    </div>
  )
}
