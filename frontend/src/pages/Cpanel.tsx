import { Fragment, useEffect, useRef, useState } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'

import { Alert, Badge, Button, Card, CardHeader, SectionHeading } from '../components/ui'
import { MinersAdmin } from '../components/cpanel/MinersAdmin'
import { LegacyAllocationReconciliation } from '../components/cpanel/LegacyAllocationReconciliation'
import { PhysicalAllocationLedger } from '../components/cpanel/PhysicalAllocationLedger'
import { FleetOperationsHealth } from '../components/cpanel/FleetOperationsHealth'
import { RigAdmin } from '../components/cpanel/RigAdmin'
import { TypedSettingEditor } from '../components/cpanel/PlatformSettingEditor'
import { ProviderSettingsPanel } from '../components/cpanel/ProviderSettingsPanel'
import { CpanelSection, KpiTile, SkeletonRows, StatusPill, TrendBars } from '../components/cpanel/primitives'
import { ApiError } from '../lib/api'
import {
  cpanelApi,
  type CpanelAnnouncement,
  type CpanelAudit,
  type CpanelKyc,
  type CpanelKycDocument,
  type CpanelMfaStatus,
  type CpanelOverview,
  type CpanelSearchResults,
  type CpanelSetting,
  type CpanelUser,
  type CpanelWithdrawal,
  type WithdrawalInspection,
} from '../lib/cpanel'
import { accrualApi, type AccrualEpoch, type ShortfallEvent } from '../lib/accrual'
import { authApi } from '../lib/endpoints'
import { IconBolt, IconClock, IconShield2, IconWallet } from '../components/icons'
import { useAuthStore } from '../stores/auth'

type Tab = 'overview' | 'users' | 'miners' | 'rigs' | 'fleet-operations' | 'allocation-reconciliation' | 'allocation-ledger' | 'withdrawals' | 'kyc' | 'accrual' | 'security' | 'settings' | 'announcements' | 'audit' | 'config'

const TAB_IDS: Tab[] = ['overview', 'users', 'miners', 'rigs', 'fleet-operations', 'allocation-reconciliation', 'allocation-ledger', 'withdrawals', 'kyc', 'accrual', 'security', 'settings', 'announcements', 'audit', 'config']
const PAGE_SIZE = 25

interface ConfirmReasonRequest {
  title: string
  description?: string
  confirmLabel: string
  reasonLabel?: string
  danger?: boolean
  onConfirm: (reason: string) => void | Promise<void>
}

function formatPendingAge(iso: string): string {
  const startedAt = new Date(iso).getTime()
  if (Number.isNaN(startedAt)) return ''
  const minutes = Math.max(0, Math.floor((Date.now() - startedAt) / 60_000))
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h ${minutes % 60}m`
  return `${Math.floor(hours / 24)}d ${hours % 24}h`
}

function formatSeriesLabel(date: string | null | undefined): string {
  if (!date) return ''
  const parsed = new Date(date)
  if (Number.isNaN(parsed.getTime())) return date
  return parsed.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

function formatLocalizedDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString()
}

function scrollToElementId(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function PaginationControls({
  page,
  total,
  busy,
  onPrevious,
  onNext,
}: {
  page: number
  total: number
  busy?: boolean
  onPrevious: () => void
  onNext: () => void
}) {
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  return (
    <div className="mt-4 flex flex-wrap items-center gap-3">
      <Button variant="secondary" className="!px-2 !py-1 !text-xs" disabled={busy || page <= 1} onClick={onPrevious}>
        Previous
      </Button>
      <span className="text-xs text-text-muted">
        Page {page} of {totalPages} · {total} total
      </span>
      <Button variant="secondary" className="!px-2 !py-1 !text-xs" disabled={busy || page >= totalPages} onClick={onNext}>
        Next
      </Button>
    </div>
  )
}

function ConfirmReasonModal({
  request,
  reason,
  busy,
  onReasonChange,
  onCancel,
  onConfirm,
}: {
  request: ConfirmReasonRequest | null
  reason: string
  busy: boolean
  onReasonChange: (value: string) => void
  onCancel: () => void
  onConfirm: () => void
}) {
  if (!request) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div role="dialog" aria-modal="true" aria-labelledby="confirm-reason-title" className="w-full max-w-md rounded-lg border border-border-subtle bg-surface-1 p-5 shadow-xl">
        <h2 id="confirm-reason-title" className="text-base font-semibold text-text-primary">
          {request.title}
        </h2>
        {request.description ? <p className="mt-1 text-sm text-text-secondary">{request.description}</p> : null}
        <div className="mt-4">
          <label htmlFor="confirm-reason" className="mb-1.5 block text-sm font-medium text-text-secondary">
            {request.reasonLabel ?? 'Reason'}
          </label>
          <input
            id="confirm-reason"
            className="input"
            value={reason}
            onChange={(event) => onReasonChange(event.target.value)}
            placeholder="Why is this action being taken?"
            disabled={busy}
          />
        </div>
        <div className="mt-5 flex flex-wrap gap-2">
          <Button variant={request.danger ? 'danger' : 'primary'} onClick={onConfirm} loading={busy} disabled={!reason.trim()}>
            {request.confirmLabel}
          </Button>
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
        </div>
      </div>
    </div>
  )
}

export function CpanelPage() {
  const user = useAuthStore((state) => state.user)
  const refreshUser = useAuthStore((state) => state.refreshUser)
  const [searchParams, setSearchParams] = useSearchParams()
  const tabParam = searchParams.get('tab')
  const tab: Tab = tabParam && (TAB_IDS as string[]).includes(tabParam) ? (tabParam as Tab) : 'overview'

  function changeTab(next: Tab) {
    setSearchParams((previous) => {
      const params = new URLSearchParams(previous)
      params.set('tab', next)
      return params
    })
  }
  const [overview, setOverview] = useState<CpanelOverview | null>(null)
  const [rigsTabLoaded, setRigsTabLoaded] = useState(false)
  const [users, setUsers] = useState<CpanelUser[]>([])
  const [withdrawals, setWithdrawals] = useState<CpanelWithdrawal[]>([])
  const [inspection, setInspection] = useState<WithdrawalInspection | null>(null)
  const [kyc, setKyc] = useState<CpanelKyc[]>([])
  const [accrualEpochs, setAccrualEpochs] = useState<AccrualEpoch[]>([])
  const [shortfalls, setShortfalls] = useState<ShortfallEvent[]>([])
  const [kycDocuments, setKycDocuments] = useState<Record<string, CpanelKycDocument[]>>({})
  const [expandedCaseId, setExpandedCaseId] = useState<string | null>(null)
  const [settings, setSettings] = useState<CpanelSetting[]>([])
  const [announcements, setAnnouncements] = useState<CpanelAnnouncement[]>([])
  const [announcementTitle, setAnnouncementTitle] = useState('')
  const [announcementBody, setAnnouncementBody] = useState('')
  const [announcementSeverity, setAnnouncementSeverity] = useState('info')
  const [announcementAudience, setAnnouncementAudience] = useState('all')
  const [announcementPublished, setAnnouncementPublished] = useState(true)
  const [announcementPinned, setAnnouncementPinned] = useState(false)
  const [announcementAcknowledgement, setAnnouncementAcknowledgement] = useState(false)
  const [editingAnnouncementId, setEditingAnnouncementId] = useState<string | null>(null)
  const [announcementPublishFrom, setAnnouncementPublishFrom] = useState<string | null>(null)
  const [mfaStatus, setMfaStatus] = useState<CpanelMfaStatus | null>(null)
  const [mfaEnrolment, setMfaEnrolment] = useState<{ device_id: string; secret: string; otpauth_uri: string } | null>(null)
  const [mfaCode, setMfaCode] = useState('')
  const [mfaDisableCode, setMfaDisableCode] = useState('')
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([])
  const [audit, setAudit] = useState<CpanelAudit[]>([])
  const [config, setConfig] = useState<Awaited<ReturnType<typeof cpanelApi.config>> | null>(null)
  const [search, setSearch] = useState('')
  const [globalSearchQuery, setGlobalSearchQuery] = useState('')
  const [globalSearchResults, setGlobalSearchResults] = useState<CpanelSearchResults | null>(null)
  const [globalSearchOpen, setGlobalSearchOpen] = useState(false)
  const [globalSearchLoading, setGlobalSearchLoading] = useState(false)
  const globalSearchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const globalSearchRequestRef = useRef(0)
  const [queueOverview, setQueueOverview] = useState<CpanelOverview | null>(null)
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null)
  const [userSearchInput, setUserSearchInput] = useState('')
  const [usersSearch, setUsersSearch] = useState('')
  const [usersStatusFilter, setUsersStatusFilter] = useState('')
  const [usersTierFilter, setUsersTierFilter] = useState('')
  const [usersStaffFilter, setUsersStaffFilter] = useState('')
  const [usersPage, setUsersPage] = useState(1)
  const [usersTotal, setUsersTotal] = useState(0)
  const [withdrawalsStatusFilter, setWithdrawalsStatusFilter] = useState('')
  const [withdrawalSearch, setWithdrawalSearch] = useState('')
  const [withdrawalsPage, setWithdrawalsPage] = useState(1)
  const [withdrawalsTotal, setWithdrawalsTotal] = useState(0)
  const [kycStatusFilter, setKycStatusFilter] = useState('')
  const [kycRiskFilter, setKycRiskFilter] = useState('')
  const [kycOverdueOnly, setKycOverdueOnly] = useState(false)
  const [kycPage, setKycPage] = useState(1)
  const [kycTotal, setKycTotal] = useState(0)
  const [auditActionFilter, setAuditActionFilter] = useState('')
  const [auditActorFilter, setAuditActorFilter] = useState('')
  const [auditCategoryFilter, setAuditCategoryFilter] = useState('')
  const [auditPage, setAuditPage] = useState(1)
  const [auditTotal, setAuditTotal] = useState(0)
  const [confirmRequest, setConfirmRequest] = useState<ConfirmReasonRequest | null>(null)
  const [confirmReason, setConfirmReason] = useState('')
  const [confirmBusy, setConfirmBusy] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [decisionReason, setDecisionReason] = useState('')
  const [confirmApproval, setConfirmApproval] = useState(false)
  const [announcementPublishUntil, setAnnouncementPublishUntil] = useState('')

  useEffect(() => {
    let cancelled = false
    cpanelApi
      .overview()
      .then((data) => {
        if (!cancelled) setQueueOverview(data)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    return () => {
      if (globalSearchTimerRef.current) clearTimeout(globalSearchTimerRef.current)
    }
  }, [])

  function refreshQueueCounts() {
    void cpanelApi
      .overview()
      .then((data) => setQueueOverview(data))
      .catch(() => undefined)
  }

  async function loadTab(next: Tab, isCancelled: () => boolean = () => false) {
    setBusy(true)
    setError(null)
    try {
      if (next === 'overview') {
        const data = await cpanelApi.overview()
        if (!isCancelled()) {
          setOverview(data)
          setQueueOverview(data)
        }
      }
      if (next === 'rigs') {
        if (!isCancelled()) setRigsTabLoaded(true)
      }
      if (next === 'users') {
        const data = await cpanelApi.users(usersSearch, {
          status: usersStatusFilter || undefined,
          kyc_tier: usersTierFilter || undefined,
          is_staff: usersStaffFilter || undefined,
          page: usersPage,
          page_size: PAGE_SIZE,
        })
        if (!isCancelled()) {
          setUsers(data.results)
          setUsersTotal(data.count)
        }
      }
      if (next === 'withdrawals') {
        const data = await cpanelApi.withdrawals({
          status: withdrawalsStatusFilter || undefined,
          search: withdrawalSearch || undefined,
          page: withdrawalsPage,
          page_size: PAGE_SIZE,
        })
        if (!isCancelled()) {
          setWithdrawals(data.results)
          setWithdrawalsTotal(data.count)
        }
      }
      if (next === 'kyc') {
        const data = await cpanelApi.kyc(kycStatusFilter, {
          risk_level: kycRiskFilter || undefined,
          overdue: kycOverdueOnly || undefined,
          page: kycPage,
          page_size: PAGE_SIZE,
        })
        if (!isCancelled()) {
          setKyc(data.results)
          setKycTotal(data.count)
        }
      }
      if (next === 'accrual') {
        const [epochs, shortfallRows] = await Promise.all([accrualApi.epochs(50), accrualApi.shortfalls(50)])
        if (!isCancelled()) {
          setAccrualEpochs(epochs.results)
          setShortfalls(shortfallRows.results)
        }
      }
      if (next === 'security') {
        const data = await cpanelApi.mfaStatus()
        if (!isCancelled()) setMfaStatus(data)
      }
      if (next === 'settings') {
        const data = await cpanelApi.settings()
        if (!isCancelled()) setSettings(data.results)
      }
      if (next === 'announcements') {
        const data = await cpanelApi.announcements()
        if (!isCancelled()) setAnnouncements(data.results)
      }
      if (next === 'audit') {
        const data = await cpanelApi.audit({
          action: auditActionFilter || undefined,
          actor: auditActorFilter || undefined,
          category: auditCategoryFilter || undefined,
          page: auditPage,
          page_size: PAGE_SIZE,
        })
        if (!isCancelled()) {
          setAudit(data.results)
          setAuditTotal(data.count)
        }
      }
      if (next === 'config') {
        const data = await cpanelApi.config()
        if (!isCancelled()) setConfig(data)
      }
      if (!isCancelled()) setLastUpdatedAt(new Date())
    } catch (cause) {
      if (!isCancelled()) setError(cause instanceof ApiError ? cause.message : 'Could not load control-panel data.')
    } finally {
      if (!isCancelled()) setBusy(false)
    }
  }

  // oxlint-disable react-hooks/exhaustive-deps -- loadTab reads the filter/page deps listed below
  useEffect(() => {
    let cancelled = false
    // oxlint-disable-next-line react/set-state-in-effect -- loadTab sets the loading flag before fetching
    void loadTab(tab, () => cancelled)
    return () => {
      cancelled = true
    }
  }, [
    tab,
    search,
    usersSearch,
    usersStatusFilter,
    usersTierFilter,
    usersStaffFilter,
    usersPage,
    withdrawalsStatusFilter,
    withdrawalSearch,
    withdrawalsPage,
    kycStatusFilter,
    kycRiskFilter,
    kycOverdueOnly,
    kycPage,
    auditActionFilter,
    auditActorFilter,
    auditCategoryFilter,
    auditPage,
    user?.is_superuser,
  ])
  // oxlint-enable react-hooks/exhaustive-deps

  if (!user?.id || (!user.is_staff && !user.is_superuser)) {
    return <Navigate to="/dashboard" replace />
  }

  async function load(next: Tab) {
    await loadTab(next)
    if (next !== 'overview') refreshQueueCounts()
  }

  function openConfirmReason(request: ConfirmReasonRequest) {
    setConfirmReason('')
    setConfirmRequest(request)
  }

  function cancelConfirmReason() {
    if (confirmBusy) return
    setConfirmRequest(null)
    setConfirmReason('')
  }

  async function runConfirmReason() {
    if (!confirmRequest || confirmBusy) return
    const reason = confirmReason.trim()
    if (!reason) return
    setConfirmBusy(true)
    try {
      await confirmRequest.onConfirm(reason)
      setConfirmRequest(null)
      setConfirmReason('')
    } finally {
      setConfirmBusy(false)
    }
  }

  async function decideWithdrawal(id: string, decision: 'approve' | 'reject') {
    const reason = decisionReason.trim()
    if (!reason) {
      setError('A reason is required for every withdrawal decision.')
      return
    }
    if (decision === 'approve' && !confirmApproval) {
      setError('Confirm that you reviewed deposits, balances and earnings before approving.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const result = await cpanelApi.decideWithdrawal(id, decision, reason)
      setDecisionReason('')
      setConfirmApproval(false)
      setInspection(await cpanelApi.inspectWithdrawal(id))
      await load('withdrawals')
      if (result.requires_second_approval) {
        setNotice('First approval recorded. A different compliance reviewer must approve before custody submission.')
      }
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Withdrawal decision failed.')
    } finally {
      setBusy(false)
    }
  }

  async function archiveAnnouncement(id: string) {
    setBusy(true)
    setError(null)
    try {
      await cpanelApi.archiveAnnouncement(id)
      await load('announcements')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not archive announcement.')
    } finally {
      setBusy(false)
    }
  }

  async function approveSetting(key: string) {
    const reason = window.prompt(`Reason for approving the pending value of ${key}:`)
    if (!reason) return
    setBusy(true)
    setError(null)
    try {
      await cpanelApi.approveSetting(key, reason)
      await load('settings')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not approve setting.')
    } finally {
      setBusy(false)
    }
  }

  async function inspectWithdrawal(id: string) {
    setBusy(true)
    setError(null)
    try {
      setInspection(await cpanelApi.inspectWithdrawal(id))
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not load withdrawal evidence.')
    } finally {
      setBusy(false)
    }
  }

  async function runKycDecision(
    id: string,
    decision: 'approve' | 'reject' | 'assign' | 'escalate',
    payload: Record<string, unknown>,
  ) {
    setBusy(true)
    setError(null)
    try {
      await cpanelApi.decideKyc(id, decision, payload)
      await load('kyc')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'KYC decision failed.')
    } finally {
      setBusy(false)
    }
  }

  async function loadKycDocuments(caseId: string) {
    setBusy(true)
    setError(null)
    try {
      const response = await cpanelApi.kycDocuments(caseId)
      setKycDocuments((current) => ({ ...current, [caseId]: response.results }))
      setExpandedCaseId((current) => (current === caseId ? null : caseId))
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not load KYC documents.')
    } finally {
      setBusy(false)
    }
  }

  async function decideKycDocument(caseId: string, documentId: string, decision: 'accept' | 'reject', reason = '') {
    setBusy(true)
    setError(null)
    try {
      await cpanelApi.decideKycDocument(documentId, decision, reason)
      const response = await cpanelApi.kycDocuments(caseId)
      setKycDocuments((current) => ({ ...current, [caseId]: response.results }))
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Document decision failed.')
    } finally {
      setBusy(false)
    }
  }

  function requestUserRole(row: CpanelUser, payload: Record<string, unknown>, actionLabel: string) {
    if (row.id === user?.id && (payload.is_staff === false || payload.is_superuser === false)) {
      setError('You cannot remove your own staff or superuser access from the control panel.')
      return
    }
    openConfirmReason({
      title: actionLabel,
      description: `${row.email} — this role change is recorded in the audit log.`,
      confirmLabel: 'Confirm role change',
      reasonLabel: 'Reason for this role change',
      onConfirm: async (reason) => {
        await runUserRoleChange(row, payload, reason)
      },
    })
  }

  async function runUserRoleChange(row: CpanelUser, payload: Record<string, unknown>, reason: string) {
    setBusy(true)
    setError(null)
    try {
      await cpanelApi.setUserRole(row.id, { ...payload, reason })
      await load('users')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Role change failed.')
    } finally {
      setBusy(false)
    }
  }

  async function beginMfa() {
    setBusy(true)
    setError(null)
    try {
      const enrolment = await authApi.mfaBegin()
      setMfaEnrolment(enrolment)
      setMfaCode('')
      setRecoveryCodes([])
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not begin MFA enrolment.')
    } finally {
      setBusy(false)
    }
  }

  async function confirmMfa() {
    if (!mfaEnrolment) return
    setBusy(true)
    setError(null)
    try {
      const response = await authApi.mfaConfirm(mfaEnrolment.device_id, mfaCode)
      setRecoveryCodes(response.recovery_codes)
      setMfaEnrolment(null)
      setMfaCode('')
      await refreshUser()
      setMfaStatus(await cpanelApi.mfaStatus())
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not confirm MFA enrolment.')
    } finally {
      setBusy(false)
    }
  }

  async function disableMfa() {
    setBusy(true)
    setError(null)
    try {
      await authApi.mfaDisable(mfaDisableCode)
      setMfaDisableCode('')
      setRecoveryCodes([])
      await refreshUser()
      setMfaStatus(await cpanelApi.mfaStatus())
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not disable MFA.')
    } finally {
      setBusy(false)
    }
  }

  function resetAnnouncementForm() {
    setAnnouncementTitle('')
    setAnnouncementBody('')
    setAnnouncementSeverity('info')
    setAnnouncementAudience('all')
    setAnnouncementPublished(true)
    setAnnouncementPinned(false)
    setAnnouncementAcknowledgement(false)
    setEditingAnnouncementId(null)
    setAnnouncementPublishFrom(null)
    setAnnouncementPublishUntil('')
  }

  function toLocalDateTimeInput(value: string | null): string {
    if (!value) return ''
    const date = new Date(value)
    if (Number.isNaN(date.getTime())) return ''
    return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
  }

  function startEditingAnnouncement(row: CpanelAnnouncement) {
    setEditingAnnouncementId(row.id)
    setAnnouncementTitle(row.title)
    setAnnouncementBody(row.body)
    setAnnouncementSeverity(row.severity)
    setAnnouncementAudience(row.audience)
    setAnnouncementPublished(row.is_published)
    setAnnouncementPinned(row.pinned)
    setAnnouncementAcknowledgement(row.requires_acknowledgement)
    setAnnouncementPublishFrom(row.publish_from)
    setAnnouncementPublishUntil(toLocalDateTimeInput(row.publish_until))
  }

  async function submitAnnouncement(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    const payload = {
      title: announcementTitle,
      body: announcementBody,
      severity: announcementSeverity,
      audience: announcementAudience,
      publish_from: announcementPublishFrom ?? new Date().toISOString(),
      publish_until: announcementPublishUntil ? new Date(announcementPublishUntil).toISOString() : null,
      is_published: announcementPublished,
      pinned: announcementPinned,
      requires_acknowledgement: announcementAcknowledgement,
    }
    try {
      if (editingAnnouncementId) {
        await cpanelApi.updateAnnouncement(editingAnnouncementId, payload)
      } else {
        await cpanelApi.createAnnouncement(payload)
      }
      resetAnnouncementForm()
      await load('announcements')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not save announcement.')
    } finally {
      setBusy(false)
    }
  }

  const tabs: { id: Tab; label: string }[] = [
    { id: 'overview', label: 'Overview' },
    { id: 'users', label: 'Users' },
    { id: 'miners', label: 'Miners' },
    { id: 'rigs', label: 'Rigs' },
    { id: 'fleet-operations', label: 'Fleet health' },
    { id: 'allocation-reconciliation', label: 'Legacy allocations' },
    { id: 'allocation-ledger', label: 'Allocation ledger' },
    { id: 'withdrawals', label: 'Withdrawals' },
    { id: 'kyc', label: 'KYC review' },
    { id: 'accrual', label: 'Accrual' },
    { id: 'security', label: 'Security' },
    { id: 'settings', label: 'Settings' },
    { id: 'announcements', label: 'Announcements' },
    { id: 'audit', label: 'Audit log' },
    { id: 'config', label: 'API & email' },
  ]

  const queues = overview?.queues ?? queueOverview?.queues
  const withdrawalsBadgeCount = (queues?.withdrawals_awaiting_first ?? 0) + (queues?.withdrawals_awaiting_second ?? 0)
  const kycBadgeCount = queues?.kyc_open ?? 0
  const configTreasuryConfigured =
    config?.custody.treasury_configured ??
    config?.custody.treasury_wallet_id_configured ??
    config?.treasury_configured ??
    (config?.custody.treasury_wallet_id ? true : undefined)
  const configSweepConfigured =
    config?.custody.sweep_configured ??
    config?.custody.sweep_task_id_configured ??
    config?.sweep_configured ??
    (config?.custody.sweep_task_id ? true : undefined)

  function goToWithdrawals(status: string) {
    setWithdrawalsStatusFilter(status)
    setWithdrawalsPage(1)
    changeTab('withdrawals')
  }

  function goToKyc(overdue: boolean) {
    setKycStatusFilter('')
    setKycRiskFilter('')
    setKycOverdueOnly(overdue)
    setKycPage(1)
    changeTab('kyc')
  }

  function goToAudit() {
    setAuditActionFilter('')
    setAuditActorFilter('')
    setAuditCategoryFilter('')
    setAuditPage(1)
    changeTab('audit')
  }

  function closeGlobalSearch() {
    setGlobalSearchOpen(false)
  }

  function handleGlobalSearchChange(value: string) {
    setGlobalSearchQuery(value)
    if (globalSearchTimerRef.current) clearTimeout(globalSearchTimerRef.current)
    const query = value.trim()
    if (!query) {
      globalSearchRequestRef.current += 1
      setGlobalSearchResults(null)
      setGlobalSearchLoading(false)
      setGlobalSearchOpen(false)
      return
    }
    setGlobalSearchOpen(true)
    globalSearchTimerRef.current = setTimeout(() => {
      const requestId = globalSearchRequestRef.current + 1
      globalSearchRequestRef.current = requestId
      setGlobalSearchLoading(true)
      cpanelApi
        .search(query)
        .then((data) => {
          if (globalSearchRequestRef.current !== requestId) return
          setGlobalSearchResults(data ?? {})
          setGlobalSearchOpen(true)
        })
        .catch(() => {
          if (globalSearchRequestRef.current !== requestId) return
          setGlobalSearchResults({ users: [], miners: [], withdrawals: [], kyc: [] })
          setGlobalSearchOpen(true)
        })
        .finally(() => {
          if (globalSearchRequestRef.current !== requestId) return
          setGlobalSearchLoading(false)
        })
    }, 300)
  }

  function goToGlobalSearchUser(email: string | undefined) {
    const value = email?.trim() ? email : globalSearchQuery.trim()
    setUserSearchInput(value)
    setUsersSearch(value)
    setUsersPage(1)
    setGlobalSearchOpen(false)
    changeTab('users')
  }

  function goToGlobalSearchMiner(name: string | undefined, userEmail: string | undefined) {
    const value = name?.trim() ? name : userEmail?.trim() ? userEmail : globalSearchQuery.trim()
    setSearch(value)
    setGlobalSearchOpen(false)
    changeTab('miners')
  }

  function goToGlobalSearchWithdrawal(userEmail: string | undefined) {
    const value = userEmail?.trim() ? userEmail : globalSearchQuery.trim()
    setWithdrawalSearch(value)
    setWithdrawalsPage(1)
    setGlobalSearchOpen(false)
    changeTab('withdrawals')
  }

  function goToGlobalSearchKyc() {
    setGlobalSearchOpen(false)
    changeTab('kyc')
  }

  const dashboard = overview?.dashboard ?? queueOverview?.dashboard
  const dashboardSeries = dashboard?.series
  const signupTrendData = (dashboardSeries?.signups ?? []).map((point) => ({
    label: formatSeriesLabel(point.date),
    value: Number(point.count ?? 0) || 0,
  }))
  const withdrawalsSeriesTotal = (dashboardSeries?.withdrawals ?? []).reduce(
    (sum, point) => sum + (Number(point.count ?? 0) || 0),
    0,
  )
  const kycSeriesTotal = (dashboardSeries?.kyc_cases ?? []).reduce(
    (sum, point) => sum + (Number(point.count ?? 0) || 0),
    0,
  )
  const providerHealth = dashboard?.provider_health
  const lastEpoch = dashboard?.last_epoch ?? null
  const recentAudit = dashboard?.recent_audit ?? []
  const overviewCounts = overview?.counts ?? {}
  const kpiUsersTotal = overviewCounts.users ?? 0
  const kpiUsersActive = overviewCounts.active_users ?? 0
  const kpiActiveMiners = overviewCounts.active_miners ?? overviewCounts.miners ?? 0
  const kpiPendingWithdrawals = queues
    ? withdrawalsBadgeCount
    : (overviewCounts.withdrawals_pending ?? 0)
  const kpiKycOpen = queues?.kyc_open ?? overviewCounts.kyc_open ?? 0
  const kpiKycOverdue = queues?.kyc_overdue ?? 0
  const globalSearchUserResults = globalSearchResults?.users ?? []
  const globalSearchMinerResults = globalSearchResults?.miners ?? []
  const globalSearchWithdrawalResults = globalSearchResults?.withdrawals ?? []
  const globalSearchKycResults = globalSearchResults?.kyc ?? []
  const globalSearchHasResults =
    globalSearchUserResults.length > 0 ||
    globalSearchMinerResults.length > 0 ||
    globalSearchWithdrawalResults.length > 0 ||
    globalSearchKycResults.length > 0

  return (
    <div className="min-h-svh bg-surface-0 px-4 py-6 text-text-primary sm:px-6 lg:px-8">
      {/* ── KPI bar ────────────────────────────────────────────────────── */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-6">
        <KpiTile
          label="Miners"
          value={42}
          sub="Active / Total"
          icon={<IconBolt />}
          tone="info"
        />
        <KpiTile
          label="Users"
          value={1234}
          sub="Active / Total"
          icon={<IconWallet />}
          tone="info"
        />
        <KpiTile
          label="KYC Cases"
          value={23}
          sub="Open"
          icon={<IconShield2 />}
          tone="warning"
        />
        <KpiTile
          label="Pending Withdrawals"
          value={5}
          sub="Awaiting approval"
          icon={<IconClock />}
          tone="warning"
        />
      </div>
      {/* ────────────────────────────────────────────────────────────────── */}
      <div className="mx-auto max-w-7xl">
        <SectionHeading title="Control Panel">
          {overview?.staff ? <Badge tone="success">Staff · {overview.staff.email}</Badge> : <Badge tone="neutral">Staff</Badge>}
        </SectionHeading>

        {(user.is_staff || user.is_superuser) && !user.mfa_enabled ? (
          <div className="mt-5">
            <Alert tone="warning" title="MFA is not enabled for this staff account">
              <p>Reads are allowed, but mutations are blocked until MFA enrolment is complete.</p>
              <p className="mt-2">
                <Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => changeTab('security')}>
                  Enrol MFA now
                </Button>
              </p>
            </Alert>
          </div>
        ) : null}

        <div className="mt-5">
          <div
            className="relative max-w-xl"
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) closeGlobalSearch()
            }}
          >
            <label htmlFor="cpanel-global-search" className="sr-only">
              Search
            </label>
            <input
              id="cpanel-global-search"
              className="input w-full"
              value={globalSearchQuery}
              onChange={(event) => handleGlobalSearchChange(event.target.value)}
              onFocus={() => {
                if (globalSearchQuery.trim()) setGlobalSearchOpen(true)
              }}
              onKeyDown={(event) => {
                if (event.key === 'Escape') closeGlobalSearch()
              }}
              placeholder="Search users, miners, withdrawals, KYC…"
              autoComplete="off"
            />
            {globalSearchOpen && globalSearchQuery.trim() ? (
              <div className="absolute top-full left-0 z-30 mt-2 max-h-96 w-[min(32rem,90vw)] overflow-y-auto rounded-lg border border-border-subtle bg-surface-1 p-2 shadow-xl">
                {globalSearchLoading && !globalSearchHasResults ? (
                  <p className="px-2 py-3 text-sm text-text-secondary">Searching…</p>
                ) : !globalSearchHasResults ? (
                  <p className="px-2 py-3 text-sm text-text-secondary">No results found.</p>
                ) : (
                  <div className="space-y-3">
                    {globalSearchUserResults.length > 0 ? (
                      <div>
                        <p className="px-2 pt-1 text-xs font-semibold tracking-wide text-text-muted uppercase">Users</p>
                        <div className="mt-1">
                          {globalSearchUserResults.map((row) => (
                            <button
                              key={String(row.id)}
                              type="button"
                              className="w-full rounded-md px-2 py-2 text-left text-sm transition-colors hover:bg-surface-2/60"
                              onClick={() => goToGlobalSearchUser(row.email)}
                            >
                              <span className="block truncate font-medium text-text-primary">{row.email ?? String(row.id)}</span>
                              <span className="mt-0.5 block truncate text-xs text-text-muted">
                                {[row.status, row.kyc_tier !== undefined ? `Tier ${row.kyc_tier}` : null, row.is_staff ? 'Staff' : null]
                                  .filter(Boolean)
                                  .join(' · ')}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    {globalSearchMinerResults.length > 0 ? (
                      <div>
                        <p className="px-2 pt-1 text-xs font-semibold tracking-wide text-text-muted uppercase">Miners</p>
                        <div className="mt-1">
                          {globalSearchMinerResults.map((row) => (
                            <button
                              key={String(row.id)}
                              type="button"
                              className="w-full rounded-md px-2 py-2 text-left text-sm transition-colors hover:bg-surface-2/60"
                              onClick={() => goToGlobalSearchMiner(row.name, row.user_email)}
                            >
                              <span className="block truncate font-medium text-text-primary">{row.name ?? `Miner ${String(row.id)}`}</span>
                              <span className="mt-0.5 block truncate text-xs text-text-muted">
                                {[row.user_email, row.status, row.hardware_class].filter(Boolean).join(' · ')}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    {globalSearchWithdrawalResults.length > 0 ? (
                      <div>
                        <p className="px-2 pt-1 text-xs font-semibold tracking-wide text-text-muted uppercase">Withdrawals</p>
                        <div className="mt-1">
                          {globalSearchWithdrawalResults.map((row) => (
                            <button
                              key={String(row.id)}
                              type="button"
                              className="w-full rounded-md px-2 py-2 text-left text-sm transition-colors hover:bg-surface-2/60"
                              onClick={() => goToGlobalSearchWithdrawal(row.user_email)}
                            >
                              <span className="block truncate font-medium text-text-primary">{row.user_email ?? String(row.id)}</span>
                              <span className="mt-0.5 block truncate text-xs text-text-muted">
                                {[row.amount !== undefined && row.asset ? `${row.amount} ${row.asset}` : row.amount, row.status]
                                  .filter(Boolean)
                                  .join(' · ')}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    {globalSearchKycResults.length > 0 ? (
                      <div>
                        <p className="px-2 pt-1 text-xs font-semibold tracking-wide text-text-muted uppercase">KYC</p>
                        <div className="mt-1">
                          {globalSearchKycResults.map((row) => (
                            <button
                              key={String(row.id)}
                              type="button"
                              className="w-full rounded-md px-2 py-2 text-left text-sm transition-colors hover:bg-surface-2/60"
                              onClick={() => goToGlobalSearchKyc()}
                            >
                              <span className="block truncate font-medium text-text-primary">{row.user_email ?? String(row.id)}</span>
                              <span className="mt-0.5 block truncate text-xs text-text-muted">
                                {[row.tier !== undefined ? `Tier ${row.tier}` : null, row.status].filter(Boolean).join(' · ')}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </div>
                )}
              </div>
            ) : null}
          </div>
        </div>

        <div className="sticky top-16 z-20 mt-3 flex flex-wrap gap-2 bg-surface-0/95 py-2 backdrop-blur">
          {tabs.map((item) => {
            const badgeCount = item.id === 'withdrawals' ? withdrawalsBadgeCount : item.id === 'kyc' ? kycBadgeCount : 0
            return (
              <button
                key={item.id}
                type="button"
                aria-label={item.label}
                className={item.id === tab ? 'btn btn-primary !py-2 !text-xs' : 'btn btn-secondary !py-2 !text-xs'}
                onClick={() => changeTab(item.id)}
              >
                {item.label}
                {badgeCount > 0 ? (
                  <Badge tone="warning" className="ml-1.5">
                    {badgeCount}
                  </Badge>
                ) : null}
              </button>
            )
          })}
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-3">
          <p className="text-xs text-text-muted">Last updated: {lastUpdatedAt ? lastUpdatedAt.toLocaleString() : '—'}</p>
          <Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => void load(tab)} loading={busy}>
            Refresh
          </Button>
        </div>

        {error ? <div className="mt-5"><Alert tone="danger" title="Control panel error">{error}</Alert></div> : null}
        {notice ? <div className="mt-5"><Alert tone="info" title="Recorded">{notice}</Alert></div> : null}

        {tab === 'overview' && overview ? (
          <div className="mt-6 space-y-4">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <KpiTile label="Users" value={kpiUsersTotal} sub={`${kpiUsersActive} active`} />
              <KpiTile
                label="Active miners"
                value={kpiActiveMiners}
                sub={overviewCounts.miners !== undefined ? `${overviewCounts.miners} total` : undefined}
              />
              <KpiTile
                label="Pending withdrawals"
                value={kpiPendingWithdrawals}
                sub={
                  queues?.withdrawals_oldest_pending_at
                    ? `Oldest pending ${formatPendingAge(queues.withdrawals_oldest_pending_at)}`
                    : 'No pending withdrawals'
                }
              />
              <KpiTile label="KYC open" value={kpiKycOpen} sub={`${kpiKycOverdue} overdue`} />
            </div>
            {queues ? (
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                <button type="button" className="card p-5 text-left" onClick={() => goToWithdrawals('pending_approval')}>
                  <p className="text-xs uppercase text-text-muted">Withdrawals awaiting first approval</p>
                  <p className="mt-2 text-3xl font-semibold">{queues.withdrawals_awaiting_first ?? 0}</p>
                  {queues.withdrawals_oldest_pending_at ? (
                    <p className="mt-1 text-xs text-text-muted">
                      Oldest pending {formatPendingAge(queues.withdrawals_oldest_pending_at)} · {new Date(queues.withdrawals_oldest_pending_at).toLocaleString()}
                    </p>
                  ) : null}
                  <p className="mt-2 text-xs text-accent-400">Review queue</p>
                </button>
                <button type="button" className="card p-5 text-left" onClick={() => goToWithdrawals('pending_approval')}>
                  <p className="text-xs uppercase text-text-muted">Withdrawals awaiting second approval</p>
                  <p className="mt-2 text-3xl font-semibold">{queues.withdrawals_awaiting_second ?? 0}</p>
                  <p className="mt-1 text-xs text-text-muted">Needs a different second reviewer</p>
                  <p className="mt-2 text-xs text-accent-400">Review queue</p>
                </button>
                <button type="button" className="card p-5 text-left" onClick={() => goToKyc(false)}>
                  <p className="text-xs uppercase text-text-muted">KYC cases open</p>
                  <p className="mt-2 text-3xl font-semibold">{queues.kyc_open ?? 0}</p>
                  <p className="mt-1 text-xs text-text-muted">{queues.kyc_overdue ?? 0} overdue</p>
                  <p className="mt-2 text-xs text-accent-400">Review queue</p>
                </button>
                <button type="button" className="card p-5 text-left" onClick={() => goToKyc(true)}>
                  <p className="text-xs uppercase text-text-muted">KYC cases overdue</p>
                  <p className="mt-2 text-3xl font-semibold">{queues.kyc_overdue ?? 0}</p>
                  <p className="mt-1 text-xs text-text-muted">Overdue only</p>
                  <p className="mt-2 text-xs text-accent-400">Review queue</p>
                </button>
                <button type="button" className="card p-5 text-left" onClick={() => goToAudit()}>
                  <p className="text-xs uppercase text-text-muted">Failed webhooks (24h)</p>
                  <p className="mt-2 text-3xl font-semibold">{queues.failed_webhooks_24h ?? 0}</p>
                  <p className="mt-1 text-xs text-text-muted">Check the audit log</p>
                  <p className="mt-2 text-xs text-accent-400">Open audit log</p>
                </button>
              </div>
            ) : null}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {Object.entries(overview.counts).map(([key, value]) => (
                <Card key={key}><p className="text-xs uppercase text-text-muted">{key.replaceAll('_', ' ')}</p><p className="mt-2 text-3xl font-semibold">{value}</p></Card>
              ))}
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <CpanelSection title="Activity — last 14 days" subtitle="Signups by day">
                {signupTrendData.length > 0 ? (
                  <TrendBars data={signupTrendData} />
                ) : (
                  <p className="text-sm text-text-secondary">No signup activity in the last 14 days.</p>
                )}
                <p className="mt-3 text-xs text-text-muted">
                  Withdrawals (14d total): {withdrawalsSeriesTotal} · KYC cases (14d total): {kycSeriesTotal}
                </p>
              </CpanelSection>
              <CpanelSection title="System health">
                <div className="space-y-2 text-sm">
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-text-secondary">
                      Email{providerHealth?.email_backend ? <span className="text-text-muted"> · {providerHealth.email_backend}</span> : null}
                    </span>
                    <Badge tone={providerHealth?.email_configured ? 'success' : 'warning'}>
                      {providerHealth?.email_configured ? 'Configured' : 'Not configured'}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-text-secondary">
                      SMS{providerHealth?.sms_backend ? <span className="text-text-muted"> · {providerHealth.sms_backend}</span> : null}
                    </span>
                    <Badge tone={providerHealth?.sms_configured ? 'success' : 'warning'}>
                      {providerHealth?.sms_configured ? 'Configured' : 'Not configured'}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-text-secondary">Custody</span>
                    <Badge tone={providerHealth?.custody_configured ? 'success' : 'warning'}>
                      {providerHealth?.custody_configured ? 'Configured' : 'Not configured'}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-text-secondary">Field encryption</span>
                    <Badge tone={providerHealth?.field_encryption_configured ? 'success' : 'warning'}>
                      {providerHealth?.field_encryption_configured ? 'Configured' : 'Not configured'}
                    </Badge>
                  </div>
                </div>
                <div className="mt-4 border-t border-border-subtle pt-4">
                  <p className="text-xs font-semibold tracking-wide text-text-muted uppercase">Last epoch</p>
                  {lastEpoch ? (
                    <p className="mt-1 text-sm text-text-secondary">
                      {[lastEpoch.algorithm, lastEpoch.status, formatLocalizedDateTime(lastEpoch.period_end), lastEpoch.distributable_amount !== undefined ? `distributable ${lastEpoch.distributable_amount}` : null]
                        .filter(Boolean)
                        .join(' · ')}
                    </p>
                  ) : (
                    <p className="mt-1 text-sm text-text-secondary">No epochs settled yet</p>
                  )}
                </div>
                <div className="mt-4 border-t border-border-subtle pt-4">
                  <p className="text-xs font-semibold tracking-wide text-text-muted uppercase">Recent audit</p>
                  {recentAudit.length > 0 ? (
                    <ul className="mt-2 space-y-2">
                      {recentAudit.map((row, index) => (
                        <li key={String(row.id ?? `${row.action ?? 'audit'}-${index}`)} className="text-sm">
                          <p className="truncate text-text-primary" title={row.reason ?? undefined}>
                            <span className="font-medium">{row.action ?? 'Audit event'}</span>
                            {row.actor_email ? <span className="text-text-secondary"> — {row.actor_email}</span> : null}
                          </p>
                          <p className="truncate text-xs text-text-muted">
                            {[formatLocalizedDateTime(row.performed_at), row.reason].filter(Boolean).join(' · ')}
                          </p>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-1 text-sm text-text-secondary">No recent audit activity.</p>
                  )}
                </div>
              </CpanelSection>
            </div>
          </div>
        ) : null}

        {tab === 'overview' && busy && !overview ? (
          <div className="mt-6">
            <SkeletonRows rows={4} />
          </div>
        ) : null}

        {tab === 'rigs' && rigsTabLoaded ? (
          <RigAdmin />
        ) : null}

        {tab === 'fleet-operations' ? <FleetOperationsHealth /> : null}

        {tab === 'allocation-reconciliation' ? <LegacyAllocationReconciliation /> : null}

        {tab === 'allocation-ledger' ? <PhysicalAllocationLedger /> : null}

        {tab === 'users' ? (
          <Card className="mt-6"><CardHeader title="Users" subtitle="Account status and verification capabilities" />
            <form
              className="mb-4 flex flex-wrap items-end gap-3"
              onSubmit={(event) => {
                event.preventDefault()
                setUsersSearch(userSearchInput)
                setSearch(userSearchInput)
                setUsersPage(1)
              }}
            >
              <div>
                <label htmlFor="cpanel-users-search" className="mb-1.5 block text-sm font-medium text-text-secondary">Search email</label>
                <input id="cpanel-users-search" className="input max-w-sm" value={userSearchInput} onChange={(event) => setUserSearchInput(event.target.value)} placeholder="Search email" />
              </div>
              <Button type="submit" loading={busy}>Search</Button>
              <div>
                <label htmlFor="cpanel-users-status" className="mb-1.5 block text-sm font-medium text-text-secondary">Status</label>
                <select id="cpanel-users-status" className="input" value={usersStatusFilter} onChange={(event) => { setUsersStatusFilter(event.target.value); setUsersPage(1) }}>
                  <option value="">Any status</option>
                  <option value="pending">Pending</option>
                  <option value="active">Active</option>
                  <option value="suspended">Suspended</option>
                  <option value="frozen">Frozen</option>
                  <option value="closed">Closed</option>
                  <option value="banned">Banned</option>
                </select>
              </div>
              <div>
                <label htmlFor="cpanel-users-tier" className="mb-1.5 block text-sm font-medium text-text-secondary">KYC tier</label>
                <select id="cpanel-users-tier" className="input" value={usersTierFilter} onChange={(event) => { setUsersTierFilter(event.target.value); setUsersPage(1) }}>
                  <option value="">Any tier</option>
                  <option value="0">Tier 0</option>
                  <option value="1">Tier 1</option>
                  <option value="2">Tier 2</option>
                  <option value="3">Tier 3</option>
                </select>
              </div>
              <div>
                <label htmlFor="cpanel-users-staff" className="mb-1.5 block text-sm font-medium text-text-secondary">Staff access</label>
                <select id="cpanel-users-staff" className="input" value={usersStaffFilter} onChange={(event) => { setUsersStaffFilter(event.target.value); setUsersPage(1) }}>
                  <option value="">Any access</option>
                  <option value="true">Staff only</option>
                  <option value="false">Customers only</option>
                </select>
              </div>
            </form>
            <div className="max-h-[32rem] overflow-auto [&_thead]:sticky [&_thead]:top-0 [&_thead_th]:bg-surface-1"><table className="w-full text-left text-sm"><thead><tr className="border-b border-border-subtle text-text-muted"><th>Email</th><th>Status</th><th>Tier</th><th>MFA</th><th>Staff access</th><th>Withdrawal</th>{user.is_superuser ? <th>Role controls</th> : null}</tr></thead><tbody>{users.length === 0 && !busy ? (<tr><td colSpan={user.is_superuser ? 7 : 6} className="py-8 text-center text-text-secondary">No users found.</td></tr>) : users.map((row) => (<tr key={row.id} className="border-b border-border-subtle transition-colors hover:bg-surface-2/40"><td className="py-3">{row.email}</td><td><StatusPill status={row.status} /></td><td>{row.kyc_tier}</td><td>{row.mfa_enabled ? 'Enabled' : 'Off'}</td><td>{row.is_superuser ? 'Superuser' : row.is_staff ? `Staff${row.groups.length ? ` · ${row.groups.join(', ')}` : ''}` : 'Customer'}</td><td>{row.can_withdraw ? 'Allowed' : 'Locked'}</td>{user.is_superuser ? (<td><div className="flex flex-wrap gap-1 py-2"><Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => requestUserRole(row, { is_staff: !row.is_staff }, row.is_staff ? 'Remove staff' : 'Make staff')}>{row.is_staff ? 'Remove staff' : 'Make staff'}</Button><Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => requestUserRole(row, { is_superuser: !row.is_superuser }, row.is_superuser ? 'Remove superuser' : 'Make superuser')}>{row.is_superuser ? 'Remove superuser' : 'Make superuser'}</Button><Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => requestUserRole(row, row.groups.includes('compliance') ? { group: 'compliance', remove_group: true } : { group: 'compliance' }, row.groups.includes('compliance') ? 'Remove compliance' : 'Add compliance')}>{row.groups.includes('compliance') ? 'Remove compliance' : 'Add compliance'}</Button><Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => requestUserRole(row, row.groups.includes('senior_compliance') ? { group: 'senior_compliance', remove_group: true } : { group: 'senior_compliance' }, row.groups.includes('senior_compliance') ? 'Remove senior compliance' : 'Add senior compliance')}>{row.groups.includes('senior_compliance') ? 'Remove senior compliance' : 'Add senior compliance'}</Button></div></td>) : null}</tr>))}</tbody></table></div><PaginationControls page={usersPage} total={usersTotal} busy={busy} onPrevious={() => setUsersPage((page) => Math.max(1, page - 1))} onNext={() => setUsersPage((page) => page + 1)} />
          </Card>
        ) : null}

        {tab === 'miners' ? <MinersAdmin search={search} /> : null}

        {tab === 'withdrawals' ? (
          <div className="mt-6 space-y-4">
            <Card><CardHeader title="Withdrawals" subtitle="Every request is held until a compliance reviewer inspects deposits, mining and earnings" />
              <div className="mb-4 flex flex-wrap items-end gap-3">
                <div>
                  <label htmlFor="cpanel-withdrawals-status" className="mb-1.5 block text-sm font-medium text-text-secondary">Status</label>
                  <select id="cpanel-withdrawals-status" className="input" value={withdrawalsStatusFilter} onChange={(event) => { setWithdrawalsStatusFilter(event.target.value); setWithdrawalsPage(1) }}>
                    <option value="">Any status</option>
                    <option value="pending_approval">Pending approval</option>
                    <option value="approved">Approved</option>
                    <option value="processing">Processing</option>
                    <option value="broadcast">Broadcast</option>
                    <option value="confirmed">Confirmed</option>
                    <option value="rejected">Rejected</option>
                    <option value="failed">Failed</option>
                    <option value="reversed">Reversed</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="cpanel-withdrawals-search" className="mb-1.5 block text-sm font-medium text-text-secondary">Email search</label>
                  <input id="cpanel-withdrawals-search" className="input max-w-sm" value={withdrawalSearch} onChange={(event) => { setWithdrawalSearch(event.target.value); setWithdrawalsPage(1) }} placeholder="Search email" />
                </div>
              </div>
              <div className="max-h-[32rem] overflow-auto [&_thead]:sticky [&_thead]:top-0 [&_thead_th]:bg-surface-1"><table className="w-full text-left text-sm"><thead><tr className="border-b border-border-subtle text-text-muted"><th>Customer</th><th>Amount</th><th>Status</th><th>Approvals</th><th>Risk</th><th>Address</th><th>Action</th></tr></thead><tbody>{withdrawals.length === 0 && !busy ? (<tr><td colSpan={7} className="py-8 text-center text-text-secondary">No withdrawals awaiting review.</td></tr>) : withdrawals.map((row) => (<tr key={row.id} className="border-b border-border-subtle transition-colors hover:bg-surface-2/40"><td className="py-3">{row.user_email}<p className="text-xs text-text-muted">{new Date(row.requested_at).toLocaleString()}</p></td><td>{row.amount} {row.asset}<p className="text-xs text-text-muted">€{row.eur_value}</p></td><td><StatusPill status={row.status} /></td><td className="text-xs">{row.approved_by ? <p>1st: {row.approved_by}</p> : <p className="text-text-muted">Awaiting first reviewer</p>}{row.second_approved_by ? <p>2nd: {row.second_approved_by}</p> : row.approved_by ? <p className="text-warn-400">Awaiting different second reviewer</p> : null}</td><td>{row.risk_flags.length ? <div className="flex max-w-[10rem] flex-wrap gap-1">{row.risk_flags.map((flag) => <Badge key={flag} tone="danger">{flag}</Badge>)}</div> : <span className="text-xs text-text-muted">score {row.risk_score}</span>}</td><td className="max-w-xs truncate font-mono text-xs">{row.destination_address}</td><td><Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => void inspectWithdrawal(row.id)} loading={busy}>{row.status === 'pending_approval' ? 'Inspect & review' : 'Inspect'}</Button></td></tr>))}</tbody></table></div><PaginationControls page={withdrawalsPage} total={withdrawalsTotal} busy={busy} onPrevious={() => setWithdrawalsPage((page) => Math.max(1, page - 1))} onNext={() => setWithdrawalsPage((page) => page + 1)} />
            </Card>

            {inspection ? (
              <Card>
                <CardHeader
                  title={`Evidence: ${inspection.withdrawal.user_email}`}
                  subtitle={`${inspection.withdrawal.amount} ${inspection.withdrawal.asset} · €${inspection.withdrawal.eur_value} · requested ${new Date(inspection.withdrawal.requested_at).toLocaleString()}`}
                  action={<Badge tone={inspection.withdrawal.status === 'pending_approval' ? 'warning' : 'neutral'}>{inspection.withdrawal.status}</Badge>}
                />
                <div className="mb-5 rounded-lg border border-border-subtle p-4">
                  <p className="text-xs uppercase text-text-muted">Destination</p>
                  <p className="mt-1 break-all font-mono text-xs">{inspection.withdrawal.destination_address}</p>
                  <div className="mt-3 grid gap-3 text-sm sm:grid-cols-3">
                    <div><span className="text-text-muted">Total debited</span><p className="font-mono">{inspection.withdrawal.total_debited} {inspection.withdrawal.asset}</p></div>
                    <div><span className="text-text-muted">Network fee</span><p className="font-mono">{inspection.withdrawal.network_fee}</p></div>
                    <div><span className="text-text-muted">Platform fee</span><p className="font-mono">{inspection.withdrawal.platform_fee}</p></div>
                  </div>
                  {inspection.withdrawal.risk_flags.length ? <div className="mt-3 flex flex-wrap gap-1">{inspection.withdrawal.risk_flags.map((flag) => <Badge key={flag} tone="danger">{flag}</Badge>)}</div> : null}
                </div>

                <div className="mb-5 rounded-lg border border-border-subtle p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-semibold">Funding evidence</p>
                    <Badge tone={Number(inspection.funding.combined_coverage_pct) >= 100 ? 'success' : 'warning'}>
                      {inspection.funding.combined_coverage_pct}% covered
                    </Badge>
                  </div>
                  <div className="mt-3 grid gap-3 text-sm sm:grid-cols-4">
                    <div><span className="text-text-muted">Withdrawal</span><p className="font-mono">€{inspection.funding.withdrawal_eur}</p></div>
                    <div><span className="text-text-muted">Lifetime credited deposits</span><p className="font-mono">€{inspection.funding.credited_deposits_eur} <span className="text-xs text-text-muted">({inspection.funding.deposit_coverage_pct}%)</span></p></div>
                    <div><span className="text-text-muted">Lifetime posted mining</span><p className="font-mono">€{inspection.funding.posted_mining_eur} <span className="text-xs text-text-muted">({inspection.funding.mining_coverage_pct}%)</span></p></div>
                    <div><span className="text-text-muted">Combined lifetime</span><p className="font-mono">€{inspection.funding.combined_eur}</p></div>
                  </div>
                  <p className="mt-2 text-xs leading-relaxed text-text-muted">
                    Coverage compares the requested EUR value with lifetime credited deposits plus lifetime posted mining accruals. It is evidence for the reviewer, not an automatic approval; check current balances and the deposit history below before deciding.
                  </p>
                </div>

                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {Object.entries(inspection.checks).map(([name, passed]) => (
                    <div key={name} className="flex items-center justify-between gap-3 rounded-lg border border-border-subtle px-3 py-2 text-sm">
                      <span className="text-text-secondary">{name.replaceAll('_', ' ')}</span>
                      <Badge tone={passed ? 'success' : 'danger'}>{passed ? 'pass' : 'attention'}</Badge>
                    </div>
                  ))}
                </div>

                <div className="mt-5 grid gap-4 lg:grid-cols-2">
                  <div className="rounded-lg border border-border-subtle p-4 text-sm">
                    <p className="mb-2 font-semibold">Customer & KYC</p>
                    <p className="text-text-secondary">{inspection.customer.email} · {inspection.customer.status} · tier {inspection.customer.kyc_tier}</p>
                    <p className="mt-1 text-text-secondary">MFA {inspection.customer.mfa_enabled ? 'enabled' : 'off'} · risk {inspection.customer.risk_score} · last login {inspection.customer.last_login ? new Date(inspection.customer.last_login).toLocaleString() : 'never'}</p>
                    <p className="mt-2 text-text-secondary">KYC case: {inspection.kyc.status ?? 'none'} · tier {inspection.kyc.tier ?? '—'} · risk {inspection.kyc.risk_level ?? '—'}{inspection.kyc.is_pep ? ' · PEP' : ''}{inspection.kyc.edd_required ? ' · EDD' : ''}</p>
                    {inspection.customer.withdrawal_lock_until ? <p className="mt-2 text-warn-400">Withdrawal lock until {new Date(inspection.customer.withdrawal_lock_until).toLocaleString()}</p> : null}
                  </div>

                  <div className="rounded-lg border border-border-subtle p-4 text-sm">
                    <p className="mb-2 font-semibold">Balances</p>
                    {inspection.balances.length === 0 ? <p className="text-text-secondary">No ledger accounts.</p> : (
                      <ul className="space-y-1">{inspection.balances.map((row, index) => <li key={`${row.asset}-${row.account_type}-${index}`} className="flex justify-between gap-3"><span className="text-text-secondary">{row.asset ?? 'fiat'} · {row.account_type}</span><span className="font-mono">{row.available}</span></li>)}</ul>
                    )}
                  </div>

                  <div className="rounded-lg border border-border-subtle p-4 text-sm">
                    <div className="mb-2 flex items-center justify-between gap-2"><p className="font-semibold">Deposits</p><span className="text-text-muted">credited €{inspection.deposits.credited_eur_total}</span></div>
                    {inspection.deposits.recent.length === 0 ? <p className="text-text-secondary">No deposits.</p> : (
                      <ul className="space-y-2">{inspection.deposits.recent.map((row) => (
                        <li key={row.id} className="rounded-md bg-surface-2/50 p-2">
                          <div className="flex justify-between gap-2"><span>{row.amount} {row.asset}</span><Badge tone={row.status === 'credited' ? 'success' : row.status === 'failed' ? 'danger' : 'warning'}>{row.status}</Badge></div>
                          <p className="mt-1 text-xs text-text-muted">{row.confirmations} conf · {new Date(row.first_seen_at).toLocaleString()}{row.swept_at ? ' · swept' : ' · unswept'}{row.requires_review ? ' · review' : ''}</p>
                        </li>
                      ))}</ul>
                    )}
                  </div>

                  <div className="rounded-lg border border-border-subtle p-4 text-sm">
                    <div className="mb-2 flex items-center justify-between gap-2"><p className="font-semibold">Mining earnings</p><span className="text-right text-text-muted">posted €{inspection.earnings.lifetime_posted_eur_total} · recent net {inspection.earnings.recent_net_total}</span></div>
                    {inspection.earnings.recent.length === 0 ? <p className="text-text-secondary">No accruals.</p> : (
                      <ul className="space-y-2">{inspection.earnings.recent.map((row) => (
                        <li key={row.id} className="rounded-md bg-surface-2/50 p-2">
                          <div className="flex justify-between gap-2"><span>{row.net_amount} {row.asset}</span><Badge tone={row.status === 'posted' ? 'success' : 'neutral'}>{row.status}</Badge></div>
                          <p className="mt-1 text-xs text-text-muted">epoch {row.epoch_id.slice(0, 8)} · share {row.hashrate_share}{row.posted_at ? ` · ${new Date(row.posted_at).toLocaleString()}` : ''}</p>
                        </li>
                      ))}</ul>
                    )}
                  </div>
                </div>

                {inspection.travel_rule ? (
                  <div className="mt-4 rounded-lg border border-border-subtle p-4 text-sm">
                    <p className="mb-2 font-semibold">Travel rule</p>
                    <p className="text-text-secondary">{inspection.travel_rule.originator_name} ({inspection.travel_rule.originator_country}) → {inspection.travel_rule.beneficiary_name} ({inspection.travel_rule.beneficiary_country}) · {inspection.travel_rule.beneficiary_is_self_hosted ? 'self-hosted' : inspection.travel_rule.beneficiary_vasp_name || 'VASP'}</p>
                    <p className="mt-1 text-xs text-text-muted">Transmission: {inspection.travel_rule.transmission_status}</p>
                  </div>
                ) : null}

                {inspection.security_events.length ? (
                  <div className="mt-4 rounded-lg border border-border-subtle p-4 text-sm">
                    <p className="mb-2 font-semibold">Recent security events</p>
                    <ul className="space-y-1">{inspection.security_events.map((event, index) => <li key={index} className="text-text-secondary">{event.severity} · {event.event_type.replaceAll('_', ' ')} · {new Date(event.created_at).toLocaleString()}</li>)}</ul>
                  </div>
                ) : null}

                {inspection.withdrawal.status === 'pending_approval' ? (
                  <div className="mt-5 space-y-3 border-t border-border-subtle pt-5">
                    <div>
                      <label htmlFor="decision-reason" className="mb-1.5 block text-sm font-medium text-text-secondary">Decision reason (recorded in the audit log)</label>
                      <input id="decision-reason" className="input" value={decisionReason} onChange={(event) => setDecisionReason(event.target.value)} placeholder="Why are you approving or rejecting this withdrawal?" maxLength={255} />
                    </div>
                    <label className="flex items-start gap-2 text-sm text-text-secondary">
                      <input type="checkbox" className="mt-1 size-4 accent-accent-500" checked={confirmApproval} onChange={(event) => setConfirmApproval(event.target.checked)} />
                      I reviewed the customer’s KYC, deposits, balances and mining earnings against this withdrawal.
                    </label>
                    <div className="flex flex-wrap gap-2">
                      <Button onClick={() => void decideWithdrawal(inspection.withdrawal.id, 'approve')} loading={busy} disabled={!decisionReason.trim() || !confirmApproval}>
                        {inspection.withdrawal.approved_by ? 'Second approval and submit' : 'Record first approval'}
                      </Button>
                      <Button variant="danger" onClick={() => void decideWithdrawal(inspection.withdrawal.id, 'reject')} loading={busy} disabled={!decisionReason.trim()}>Reject and release funds</Button>
                      <Button variant="secondary" onClick={() => setInspection(null)}>Close</Button>
                    </div>
                    {inspection.withdrawal.approved_by ? <Alert tone="warning" title="First approval already recorded">A different compliance reviewer must provide the second approval. The same person cannot submit.</Alert> : null}
                  </div>
                ) : (
                  <div className="mt-5 flex gap-2 border-t border-border-subtle pt-5">
                    <p className="text-sm text-text-secondary">This withdrawal is no longer awaiting a decision.</p>
                    <Button variant="secondary" onClick={() => setInspection(null)}>Close</Button>
                  </div>
                )}
                {!inspection.all_checks_pass ? <div className="mt-4"><Alert tone="warning" title="Some evidence checks need attention">Review the highlighted checks before approving. Approval remains your recorded decision and is audited.</Alert></div> : null}
              </Card>
            ) : null}
          </div>
        ) : null}

        {tab === 'kyc' ? (
          <Card className="mt-6">
            <CardHeader title="KYC review" subtitle="Compliance reviewer queue, document evidence and EDD escalation" />
            <div className="mb-4 flex flex-wrap items-end gap-3">
              <div>
                <label htmlFor="cpanel-kyc-status" className="mb-1.5 block text-sm font-medium text-text-secondary">Status</label>
                <select id="cpanel-kyc-status" className="input" value={kycStatusFilter} onChange={(event) => { setKycStatusFilter(event.target.value); setKycPage(1) }}>
                  <option value="">Any status</option>
                  <option value="not_started">Not started</option>
                  <option value="draft">Draft</option>
                  <option value="submitted">Submitted</option>
                  <option value="in_review">In review</option>
                  <option value="info_requested">Info requested</option>
                  <option value="approved">Approved</option>
                  <option value="rejected">Rejected</option>
                  <option value="expired">Expired</option>
                  <option value="cancelled">Cancelled</option>
                </select>
              </div>
              <div>
                <label htmlFor="cpanel-kyc-risk" className="mb-1.5 block text-sm font-medium text-text-secondary">Risk level</label>
                <select id="cpanel-kyc-risk" className="input" value={kycRiskFilter} onChange={(event) => { setKycRiskFilter(event.target.value); setKycPage(1) }}>
                  <option value="">Any risk</option>
                  <option value="low">Low</option>
                  <option value="medium">Medium</option>
                  <option value="high">High</option>
                  <option value="prohibited">Prohibited</option>
                </select>
              </div>
              <label className="flex items-center gap-2 pb-2 text-sm text-text-secondary">
                <input type="checkbox" className="size-4 accent-accent-500" checked={kycOverdueOnly} onChange={(event) => { setKycOverdueOnly(event.target.checked); setKycPage(1) }} />
                Overdue only
              </label>
            </div>
            <div className="max-h-[32rem] overflow-auto [&_thead]:sticky [&_thead]:top-0 [&_thead_th]:bg-surface-1">
              <table className="w-full text-left text-sm">
                <thead><tr className="border-b border-border-subtle text-text-muted"><th>Customer</th><th>Tier</th><th>Status</th><th>Risk</th><th>Actions</th></tr></thead>
                <tbody>
                  {kyc.length === 0 && !busy ? (
                    <tr><td colSpan={5} className="py-8 text-center text-text-secondary">No KYC cases awaiting review.</td></tr>
                  ) : null}
                  {kyc.map((row) => (
                    <Fragment key={row.id}>
                      <tr className="border-b border-border-subtle align-top transition-colors hover:bg-surface-2/40">
                        <td className="py-3">{row.user_email}<div className="text-xs text-text-muted">{row.submitted_at ? new Date(row.submitted_at).toLocaleString() : 'Not submitted'}{row.is_overdue ? ' · Overdue' : ''}</div></td>
                        <td>{row.tier}</td>
                        <td><StatusPill status={row.status} /></td>
                        <td><div className="flex flex-wrap gap-1">{row.risk_level}{row.is_pep ? <Badge tone="warning">PEP</Badge> : null}{row.edd_required ? <Badge tone="warning">EDD required</Badge> : null}</div></td>
                        <td>
                          <div className="flex flex-wrap gap-1 py-2">
                            <Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => void loadKycDocuments(row.id)}>Documents</Button>
                            <Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => void runKycDecision(row.id, 'assign', {})}>Assign to me</Button>
                            <Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => openConfirmReason({ title: 'Escalate to EDD', description: row.user_email, confirmLabel: 'Escalate', reasonLabel: 'Escalation reason', onConfirm: (reason) => runKycDecision(row.id, 'escalate', { reason }) })}>Escalate to EDD</Button>
                            <Button className="!px-2 !py-1 !text-xs" onClick={() => openConfirmReason({ title: 'Approve KYC case', description: row.user_email, confirmLabel: 'Approve', reasonLabel: 'Approval reason', onConfirm: (reason) => runKycDecision(row.id, 'approve', { reason, risk_level: row.risk_level }) })}>Approve</Button>
                            <Button variant="danger" className="!px-2 !py-1 !text-xs" onClick={() => openConfirmReason({ title: 'Reject KYC case', description: row.user_email, confirmLabel: 'Reject', reasonLabel: 'Rejection reason', danger: true, onConfirm: (reason) => runKycDecision(row.id, 'reject', { reason, code: 'reviewer_decision' }) })}>Reject</Button>
                          </div>
                        </td>
                      </tr>
                      {expandedCaseId === row.id ? (
                        <tr className="border-b border-border-subtle bg-surface-2/40">
                          <td colSpan={5} className="py-4">
                            <p className="mb-3 text-xs font-semibold tracking-wide text-text-muted uppercase">Review documents</p>
                            {(kycDocuments[row.id] ?? []).length === 0 ? (
                              <p className="text-sm text-text-secondary">No documents have been uploaded for this case.</p>
                            ) : (
                              <div className="grid gap-3 md:grid-cols-2">
                                {(kycDocuments[row.id] ?? []).map((document) => (
                                  <div key={document.id} className="rounded-lg border border-border-subtle bg-surface-1 p-3 text-sm">
                                    <div className="flex items-start justify-between gap-3">
                                      <div>
                                        <p className="font-medium">{document.document_type}</p>
                                        <p className="text-xs text-text-muted">{document.full_name_on_document || 'Name not captured'} · {document.issuing_country || 'Country not captured'}{document.expiry_date ? ` · expires ${document.expiry_date}` : ''}</p>
                                      </div>
                                      <Badge tone={document.status === 'accepted' ? 'success' : document.status === 'rejected' ? 'danger' : 'neutral'}>{document.status}</Badge>
                                    </div>
                                    {document.rejection_reason ? <p className="mt-2 text-xs text-danger-400">{document.rejection_reason}</p> : null}
                                    <div className="mt-3 flex flex-wrap gap-2">
                                      {document.image_url ? <a className="btn btn-secondary !py-1.5 !text-xs" href={document.image_url} target="_blank" rel="noreferrer">View document</a> : null}
                                      <Button className="!px-2 !py-1 !text-xs" onClick={() => void decideKycDocument(row.id, document.id, 'accept')}>Accept</Button>
                                      <Button variant="danger" className="!px-2 !py-1 !text-xs" onClick={() => openConfirmReason({ title: 'Reject KYC document', description: document.document_type, confirmLabel: 'Reject', reasonLabel: 'Rejection reason', danger: true, onConfirm: (reason) => decideKycDocument(row.id, document.id, 'reject', reason) })}>Reject</Button>
                                    </div>
                                  </div>
                                ))}
                              </div>
                            )}
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
            <PaginationControls page={kycPage} total={kycTotal} busy={busy} onPrevious={() => setKycPage((page) => Math.max(1, page - 1))} onNext={() => setKycPage((page) => page + 1)} />
          </Card>
        ) : null}

        {tab === 'accrual' ? (
          <div className="mt-6 space-y-4">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Card><p className="text-xs uppercase text-text-muted">Epochs</p><p className="mt-2 text-3xl font-semibold">{accrualEpochs.length}</p></Card>
              <Card><p className="text-xs uppercase text-text-muted">Settled</p><p className="mt-2 text-3xl font-semibold">{accrualEpochs.filter((epoch) => epoch.status === 'settled').length}</p></Card>
              <Card><p className="text-xs uppercase text-text-muted">Shortfalls</p><p className="mt-2 text-3xl font-semibold">{shortfalls.length}</p></Card>
              <Card><p className="text-xs uppercase text-text-muted">Failed</p><p className="mt-2 text-3xl font-semibold">{accrualEpochs.filter((epoch) => epoch.status === 'failed').length}</p></Card>
            </div>

            <Card><CardHeader title="Accrual epochs" subtitle="Settlement status, real distributable amounts and ledger outcomes" />
              <div className="max-h-[32rem] overflow-auto [&_thead]:sticky [&_thead]:top-0 [&_thead_th]:bg-surface-1"><table className="w-full text-left text-sm"><thead><tr className="border-b border-border-subtle text-text-muted"><th>Epoch</th><th>Algorithm</th><th>Status</th><th>Distributable</th><th>Distributed</th><th>Miners</th><th>Shortfalls</th></tr></thead><tbody>{accrualEpochs.length === 0 ? <tr><td colSpan={7} className="py-8 text-center text-text-secondary">No accrual epochs recorded.</td></tr> : accrualEpochs.map((epoch) => (<tr key={epoch.id} className="border-b border-border-subtle transition-colors hover:bg-surface-2/40"><td className="py-3">{new Date(epoch.period_end).toLocaleString()}</td><td>{epoch.algorithm}</td><td><StatusPill status={epoch.status} /></td><td>{epoch.distributable_amount}</td><td>{epoch.total_distributed}</td><td>{epoch.active_miner_count}</td><td>{epoch.error_detail || '—'}</td></tr>))}</tbody></table></div>
            </Card>

            <Card><CardHeader title="Shortfall events" subtitle="Under-distribution, causes and disclosure status" /><div className="space-y-2">{shortfalls.length === 0 ? <p className="text-sm text-text-secondary">No shortfall events.</p> : shortfalls.map((shortfall) => (<div key={shortfall.id} className="rounded-lg border border-border-subtle p-3 text-sm"><div className="flex justify-between gap-3"><strong>{shortfall.shortfall_amount}</strong><Badge tone="warning">{shortfall.resolution}</Badge></div><p className="mt-1 text-text-secondary">{shortfall.reason.replace(/_/g, ' ')} · {shortfall.detail || 'No detail'}</p><p className="mt-1 text-xs text-text-muted">Customer disclosure: {shortfall.customer_disclosure_published ? 'published' : 'not published'}</p></div>))}</div></Card>
          </div>
        ) : null}

        {tab === 'security' ? (
          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader title="Two-factor authentication" subtitle="Protect staff access with an authenticator app" />
              <div className="mb-4 flex items-center gap-2">
                <Badge tone={mfaStatus?.mfa_enabled ? 'success' : 'warning'}>{mfaStatus?.mfa_enabled ? 'Enabled' : 'Not enabled'}</Badge>
                <span className="text-sm text-text-secondary">{mfaStatus?.confirmed_devices ?? 0} confirmed device(s)</span>
              </div>
              {!mfaStatus?.mfa_enabled ? (
                <div className="space-y-4">
                  <p className="text-sm leading-relaxed text-text-secondary">Generate a new TOTP secret, add it to your authenticator app, then confirm with a six-digit code.</p>
                  <Button onClick={() => void beginMfa()} loading={busy}>Begin enrolment</Button>
                  {mfaEnrolment ? (
                    <div className="space-y-3 rounded-lg border border-border-subtle p-4">
                      <div><p className="text-xs text-text-muted">Manual secret</p><code className="break-all">{mfaEnrolment.secret}</code></div>
                      <div><p className="text-xs text-text-muted">Authenticator URI</p><a className="break-all text-accent-400 hover:underline" href={mfaEnrolment.otpauth_uri}>{mfaEnrolment.otpauth_uri}</a></div>
                      <label className="block text-sm font-medium text-text-secondary" htmlFor="mfa-confirm-code">Confirmation code</label>
                      <input id="mfa-confirm-code" className="input font-mono tracking-[0.2em]" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={mfaCode} onChange={(event) => setMfaCode(event.target.value.replace(/\D/g, ''))} placeholder="123456" />
                      <Button onClick={() => void confirmMfa()} loading={busy} disabled={mfaCode.length !== 6}>Confirm and enable</Button>
                    </div>
                  ) : null}
                </div>
              ) : (
                <div className="space-y-3">
                  <p className="text-sm leading-relaxed text-text-secondary">Disable 2FA only with a current authenticator or recovery code. This action is audited by the authentication services.</p>
                  <label className="block text-sm font-medium text-text-secondary" htmlFor="mfa-disable-code">Current code</label>
                  <input id="mfa-disable-code" className="input font-mono tracking-[0.2em]" autoComplete="one-time-code" value={mfaDisableCode} onChange={(event) => setMfaDisableCode(event.target.value)} placeholder="123456 or ABCDE-12345" />
                  <Button variant="danger" onClick={() => void disableMfa()} loading={busy} disabled={!mfaDisableCode.trim()}>Disable 2FA</Button>
                </div>
              )}
            </Card>
            <Card>
              <CardHeader title="Recovery codes" subtitle="Shown once after enrolment; store them offline" />
              {recoveryCodes.length ? (
                <div className="space-y-3">
                  <Alert tone="warning" title="Save these codes now">They will not be shown again. Each code can be used once.</Alert>
                  <div className="grid grid-cols-2 gap-2">{recoveryCodes.map((code) => <code key={code} className="rounded-lg bg-surface-2 px-3 py-2 text-center text-sm">{code}</code>)}</div>
                </div>
              ) : (
                <p className="text-sm text-text-secondary">No new recovery codes have been generated in this session.</p>
              )}
            </Card>
          </div>
        ) : null}

        {tab === 'settings' ? (
          <div className="mt-6 space-y-3">
            <div className="flex flex-wrap gap-2" aria-label="Settings sections">
              <Button
                variant="secondary"
                className="!px-2 !py-1 !text-xs"
                onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}
              >
                Platform controls
              </Button>
              <Button
                variant="secondary"
                className="!px-2 !py-1 !text-xs"
                onClick={() => scrollToElementId('provider-smtp-host')}
              >
                Email &amp; SMS providers
              </Button>
              <Button
                variant="secondary"
                className="!px-2 !py-1 !text-xs"
                onClick={() => scrollToElementId('provider-fystack-base-url')}
              >
                Fystack custody
              </Button>
            </div>
          <Card><CardHeader title="Platform settings" subtitle="Runtime controls; sensitive values remain masked" /><div className="space-y-3">{settings.map((row) => (<div key={row.key} className="grid gap-3 rounded-lg border border-border-subtle p-3 sm:grid-cols-[1fr_260px]"><div><p className="font-medium">{row.key}</p><p className="text-xs text-text-muted">{row.description}</p>{row.requires_dual_authorisation ? <Badge tone="warning">Dual approval</Badge> : null}{row.pending_value ? <p className="mt-1 text-xs text-warn-400">Pending: <code>{row.pending_value}</code></p> : null}</div><div className="flex flex-wrap items-center gap-2"><code className="min-w-0 flex-1 truncate">{row.value}</code>{!row.is_sensitive ? <TypedSettingEditor setting={row} disabled={!user.is_superuser} onSave={(key, value, reason) => { void cpanelApi.updateSetting(key, value, reason).then(() => load('settings')).catch((cause) => setError(cause instanceof ApiError ? cause.message : 'Setting update failed.')) }} /> : null}{user.is_superuser && row.pending_value ? <Button onClick={() => void approveSetting(row.key)} loading={busy}>Approve pending</Button> : null}</div></div>))}</div>
          <ProviderSettingsPanel isSuperuser={user.is_superuser} onNotice={setNotice} onError={setError} />
          </Card>
          </div>
        ) : null}

        {tab === 'announcements' ? (
          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader title={editingAnnouncementId ? 'Edit announcement' : 'Create announcement'} subtitle="Publish operational, maintenance and earnings-impact notices" />
              <form onSubmit={submitAnnouncement} className="space-y-4">
                <div><label className="mb-1.5 block text-sm font-medium text-text-secondary" htmlFor="announcement-title">Title</label><input id="announcement-title" className="input" required maxLength={190} value={announcementTitle} onChange={(event) => setAnnouncementTitle(event.target.value)} /></div>
                <div><label className="mb-1.5 block text-sm font-medium text-text-secondary" htmlFor="announcement-body">Message</label><textarea id="announcement-body" className="input min-h-32" required value={announcementBody} onChange={(event) => setAnnouncementBody(event.target.value)} /></div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div><label className="mb-1.5 block text-sm font-medium text-text-secondary" htmlFor="announcement-severity">Severity</label><select id="announcement-severity" className="input" value={announcementSeverity} onChange={(event) => setAnnouncementSeverity(event.target.value)}><option value="info">Info</option><option value="warning">Warning</option><option value="critical">Critical</option><option value="earnings_impact">Earnings impact</option></select></div>
                  <div><label className="mb-1.5 block text-sm font-medium text-text-secondary" htmlFor="announcement-audience">Audience</label><select id="announcement-audience" className="input" value={announcementAudience} onChange={(event) => setAnnouncementAudience(event.target.value)}><option value="all">All users</option><option value="tier0">Tier 0</option><option value="verified">Verified</option><option value="renters">Renters</option><option value="affected_by_epoch">Affected by epoch</option></select></div>
                </div>
                <div>
                  <label className="mb-1.5 block text-sm font-medium text-text-secondary" htmlFor="announcement-until">Publish until <span className="text-text-muted">(optional)</span></label>
                  <input id="announcement-until" type="datetime-local" className="input" value={announcementPublishUntil} onChange={(event) => setAnnouncementPublishUntil(event.target.value)} />
                </div>
                <div className="grid gap-2 text-sm text-text-secondary sm:grid-cols-3">
                  <label className="flex items-center gap-2"><input type="checkbox" checked={announcementPublished} onChange={(event) => setAnnouncementPublished(event.target.checked)} /> Published</label>
                  <label className="flex items-center gap-2"><input type="checkbox" checked={announcementPinned} onChange={(event) => setAnnouncementPinned(event.target.checked)} /> Pinned</label>
                  <label className="flex items-center gap-2"><input type="checkbox" checked={announcementAcknowledgement} onChange={(event) => setAnnouncementAcknowledgement(event.target.checked)} /> Requires acknowledgement</label>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button type="submit" loading={busy}>{editingAnnouncementId ? 'Save announcement' : 'Create announcement'}</Button>
                  {editingAnnouncementId ? <Button type="button" variant="secondary" onClick={resetAnnouncementForm}>Cancel edit</Button> : null}
                </div>
              </form>
            </Card>
            <Card>
              <CardHeader title="Published notices" subtitle="Current operational communications" />
              <div className="space-y-2">
                {announcements.length === 0 ? <p className="text-sm text-text-secondary">No announcements yet.</p> : announcements.map((row) => (
                  <div key={row.id} className="rounded-lg border border-border-subtle p-3 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2"><strong>{row.title}</strong><div className="flex gap-1"><Badge tone={row.is_published ? 'success' : 'neutral'}>{row.is_published ? 'Published' : 'Draft'}</Badge>{row.pinned ? <Badge tone="info">Pinned</Badge> : null}<Button variant="secondary" className="!px-2 !py-1 !text-xs" onClick={() => startEditingAnnouncement(row)}>Edit</Button><Button variant="danger" className="!px-2 !py-1 !text-xs" onClick={() => void archiveAnnouncement(row.id)}>Archive</Button></div></div>
                    <p className="mt-1 line-clamp-2 text-text-secondary">{row.body}</p>
                    <p className="mt-1 text-xs text-text-muted">{row.severity} · {row.audience} · {new Date(row.publish_from).toLocaleString()}{row.publish_until ? ` → ${new Date(row.publish_until).toLocaleString()}` : ''}</p>
                  </div>
                ))}
              </div>
            </Card>
          </div>
        ) : null}

        {tab === 'audit' ? (
          <Card className="mt-6">
            <CardHeader title="Staff audit" subtitle="Append-only privileged operations" />
            <div className="mb-4 flex flex-wrap items-end gap-3">
              <div>
                <label htmlFor="cpanel-audit-action" className="mb-1.5 block text-sm font-medium text-text-secondary">Action</label>
                <input id="cpanel-audit-action" className="input max-w-sm" value={auditActionFilter} onChange={(event) => { setAuditActionFilter(event.target.value); setAuditPage(1) }} placeholder="e.g. withdrawal.approve" />
              </div>
              <div>
                <label htmlFor="cpanel-audit-actor" className="mb-1.5 block text-sm font-medium text-text-secondary">Actor email</label>
                <input id="cpanel-audit-actor" className="input max-w-sm" value={auditActorFilter} onChange={(event) => { setAuditActorFilter(event.target.value); setAuditPage(1) }} placeholder="Search email" />
              </div>
              <div>
                <label htmlFor="cpanel-audit-category" className="mb-1.5 block text-sm font-medium text-text-secondary">Category</label>
                <select id="cpanel-audit-category" className="input" value={auditCategoryFilter} onChange={(event) => { setAuditCategoryFilter(event.target.value); setAuditPage(1) }}>
                  <option value="">Any category</option>
                  <option value="compliance">Compliance</option>
                  <option value="custody">Custody</option>
                  <option value="ledger">Ledger</option>
                  <option value="fleet">Fleet</option>
                  <option value="commerce">Commerce</option>
                  <option value="account">Account</option>
                  <option value="config">Config</option>
                  <option value="security">Security</option>
                </select>
              </div>
            </div>
            {audit.length === 0 && !busy ? (
              <p className="py-8 text-center text-sm text-text-secondary">No audit entries found.</p>
            ) : (
              <div className="max-h-[32rem] space-y-2 overflow-y-auto pr-1 [&_thead]:sticky [&_thead]:top-0 [&_thead_th]:bg-surface-1">{audit.map((row) => (<div key={row.id} className="rounded-lg border border-border-subtle p-3 text-sm transition-colors hover:bg-surface-2/40"><div className="flex justify-between"><strong>{row.action}</strong><span className="text-xs text-text-muted">{row.performed_at}</span></div><p className="mt-1 text-text-secondary">{row.actor}{row.reason ? ` · ${row.reason}` : ''}</p></div>))}</div>
            )}
            <PaginationControls page={auditPage} total={auditTotal} busy={busy} onPrevious={() => setAuditPage((page) => Math.max(1, page - 1))} onNext={() => setAuditPage((page) => page + 1)} />
          </Card>
        ) : null}

        {tab === 'config' && config ? (
          <div className="mt-6 space-y-4">
            <div className="grid gap-4 lg:grid-cols-2">
              <Card><CardHeader title="Email" /><p>Backend: <code>{config.email.backend}</code></p><p>From: {config.email.from}</p><Badge tone={config.email.configured ? 'success' : 'warning'}>{config.email.configured ? 'Configured' : 'Not configured'}</Badge></Card>
              <Card><CardHeader title="SMS" /><p>Backend: <code>{config.sms.backend}</code></p><p>Sender: {config.sms.sender}</p><Badge tone={config.sms.configured ? 'success' : 'warning'}>{config.sms.configured ? 'Configured' : 'Not configured'}</Badge></Card>
              <Card>
                <CardHeader title="Custody" />
                <p>Base: <code>{config.custody.base_url}</code></p>
                <p>API key: {config.custody.api_key_configured ? 'Configured' : 'Missing'}</p>
                <p>Webhook key: {config.custody.webhook_key_configured ? 'Configured' : 'Missing'}</p>
                {configTreasuryConfigured !== undefined ? <p>Treasury wallet: {configTreasuryConfigured ? 'Configured' : 'Not configured'}</p> : null}
                {configSweepConfigured !== undefined ? <p>Sweep task: {configSweepConfigured ? 'Configured' : 'Not configured'}</p> : null}
              </Card>
              <Card><CardHeader title="Encryption & media" /><p>Field encryption: {config.field_encryption.configured ? 'Configured' : 'Missing'}</p><p>Media root: <code>{config.media.root}</code></p></Card>
            </div>
            <Button variant="secondary" onClick={() => changeTab('settings')}>Manage providers in Settings</Button>
          </div>
        ) : null}
      </div>
      <ConfirmReasonModal request={confirmRequest} reason={confirmReason} busy={confirmBusy} onReasonChange={setConfirmReason} onCancel={cancelConfirmReason} onConfirm={() => void runConfirmReason()} />
    </div>
  )
}
