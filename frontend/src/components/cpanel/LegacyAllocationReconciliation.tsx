import { useCallback, useEffect, useState } from 'react'

import {
  cpanelApi,
  type LegacyAllocationMiner,
  type LegacyAllocationRigCandidate,
  type LegacyAllocationQueue,
} from '../../lib/cpanel'
import { formatHashrate } from '../../lib/format'
import { Alert, Badge, Button, Card, CardHeader, SectionHeading } from '../ui'
import { StatusPill } from './primitives'

interface AllocationDraft {
  rig_id: string
  hashrate_ths: string
}

const DEFAULT_REASON = 'Verified physical rig serial number, facility and real collector telemetry.'

function asNumber(value: string): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

export function LegacyAllocationReconciliation() {
  const [queue, setQueue] = useState<LegacyAllocationQueue | null>(null)
  const [eligibleRigs, setEligibleRigs] = useState<LegacyAllocationRigCandidate[]>([])
  const [selectedMinerId, setSelectedMinerId] = useState<string | null>(null)
  const [drafts, setDrafts] = useState<AllocationDraft[]>([])
  const [reason, setReason] = useState(DEFAULT_REASON)
  const [loading, setLoading] = useState(false)
  const [candidatesLoading, setCandidatesLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const loadQueue = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await cpanelApi.legacyAllocationQueue()
      setQueue(data)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load unbacked contracts.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadQueue()
  }, [loadQueue])

  useEffect(() => {
    let cancelled = false
    if (!selectedMinerId) {
      setEligibleRigs([])
      setDrafts([])
      return () => {
        cancelled = true
      }
    }
    setCandidatesLoading(true)
    setError(null)
    cpanelApi.legacyAllocationQueue(selectedMinerId)
      .then((data) => {
        if (cancelled) return
        setQueue(data)
        setEligibleRigs(data.eligible_rigs)
        const first = data.eligible_rigs[0]
        if (first) {
          const target = data.unbacked_miners.find((miner) => miner.id === selectedMinerId)
          const initialAmount = Math.min(
            asNumber(target?.effective_hashrate_ths ?? '0'),
            asNumber(first.available_hashrate_ths),
          )
          setDrafts([{ rig_id: first.id, hashrate_ths: initialAmount > 0 ? String(initialAmount) : '' }])
        } else {
          setDrafts([])
        }
      })
      .catch((cause) => {
        if (!cancelled) {
          setEligibleRigs([])
          setDrafts([])
          setError(cause instanceof Error ? cause.message : 'Could not load eligible physical rigs.')
        }
      })
      .finally(() => {
        if (!cancelled) setCandidatesLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [selectedMinerId])

  const selectedMiner = queue?.unbacked_miners.find((miner) => miner.id === selectedMinerId) ?? null
  const requiredHashrate = asNumber(selectedMiner?.effective_hashrate_ths ?? '0')
  const allocatedHashrate = drafts.reduce((total, row) => total + asNumber(row.hashrate_ths), 0)
  const remainingHashrate = Math.max(0, requiredHashrate - allocatedHashrate)
  const selectedRigIds = drafts.map((row) => row.rig_id).filter(Boolean)
  const allocationComplete = selectedMiner !== null
    && drafts.length > 0
    && drafts.every((row) => row.rig_id && asNumber(row.hashrate_ths) > 0)
    && Math.abs(allocatedHashrate - requiredHashrate) < 0.000000001
    && drafts.every((row) => {
      const rig = eligibleRigs.find((item) => item.id === row.rig_id)
      return Boolean(rig) && asNumber(row.hashrate_ths) <= asNumber(rig?.available_hashrate_ths ?? '0')
    })

  const availableForDraft = eligibleRigs.filter((rig) => !selectedRigIds.includes(rig.id))

  function selectMiner(miner: LegacyAllocationMiner) {
    setSelectedMinerId(miner.id)
    setNotice(null)
    setError(null)
    setReason(DEFAULT_REASON)
  }

  function updateDraftRig(index: number, rigId: string) {
    const rig = eligibleRigs.find((item) => item.id === rigId)
    const assignedElsewhere = drafts.reduce(
      (total, row, rowIndex) => rowIndex === index ? total : total + asNumber(row.hashrate_ths),
      0,
    )
    const remaining = Math.max(0, requiredHashrate - assignedElsewhere)
    const defaultAmount = rig ? Math.min(remaining, asNumber(rig.available_hashrate_ths)) : 0
    setDrafts((current) => current.map((row, rowIndex) => rowIndex === index
      ? { rig_id: rigId, hashrate_ths: defaultAmount > 0 ? String(defaultAmount) : '' }
      : row))
  }

  function updateDraftHashrate(index: number, value: string) {
    setDrafts((current) => current.map((row, rowIndex) => rowIndex === index
      ? { ...row, hashrate_ths: value }
      : row))
  }

  function addRigRow() {
    if (!availableForDraft.length || remainingHashrate <= 0) return
    setDrafts((current) => [...current, { rig_id: '', hashrate_ths: '' }])
  }

  function removeRigRow(index: number) {
    setDrafts((current) => current.filter((_row, rowIndex) => rowIndex !== index))
  }

  async function submitReconciliation(event: React.FormEvent) {
    event.preventDefault()
    if (!selectedMiner || !allocationComplete || !reason.trim()) return
    setSaving(true)
    setError(null)
    setNotice(null)
    try {
      const result = await cpanelApi.reconcileLegacyAllocations(selectedMiner.id, {
        allocations: drafts.map((row) => ({
          rig_id: row.rig_id,
          hashrate_ths: row.hashrate_ths,
        })),
        reason: reason.trim(),
      })
      setNotice(
        `Physical backing updated for ${selectedMiner.miner_name || selectedMiner.sku_name}: ${formatHashrate(result.allocated_hashrate_ths)} across ${result.allocations.length} rig(s).`,
      )
      setSelectedMinerId(null)
      setEligibleRigs([])
      setDrafts([])
      await loadQueue()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not reconcile this contract.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="mt-6 space-y-6">
      <div>
        <SectionHeading title="Legacy physical allocation reconciliation" />
        <p className="-mt-3 text-sm text-text-secondary">
          Assign existing customer contracts to verified, operating hardware. This does not change contract terms,
          balances or earnings.
        </p>
      </div>

      {error ? <Alert tone="danger">{error}</Alert> : null}
      {notice ? <Alert tone="success">{notice}</Alert> : null}

      <Alert tone="warning" title="Manual verification required">
        Only rigs with a matching algorithm, operational facility, online status and fresh real collector telemetry
        appear as candidates. Check the physical serial number and facility before assigning capacity. Simulator
        readings are never accepted.
      </Alert>

      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <p className="text-xs uppercase text-text-muted">Unbacked contracts</p>
          <p className="mt-2 text-2xl font-semibold">{queue?.unbacked_miners.length ?? '—'}</p>
        </Card>
        <Card>
          <p className="text-xs uppercase text-text-muted">Manual review needed</p>
          <p className="mt-2 text-2xl font-semibold">{queue?.manual_review_required ?? '—'}</p>
        </Card>
        <Card>
          <p className="text-xs uppercase text-text-muted">Eligible physical rigs</p>
          <p className="mt-2 text-2xl font-semibold">{eligibleRigs.length}</p>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="Contracts requiring backing"
          subtitle="Contracts with missing, incomplete or unhealthy physical mappings can be reviewed and reassigned."
          action={<Button variant="secondary" onClick={() => void loadQueue()} loading={loading}>Refresh</Button>}
        />
        {loading && !queue ? (
          <p className="py-5 text-sm text-text-secondary">Loading unbacked contracts…</p>
        ) : queue?.unbacked_miners.length ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[42rem] text-left text-sm">
              <thead>
                <tr className="border-b border-border-subtle text-xs text-text-muted">
                  <th className="py-2 pr-3">Customer / contract</th>
                  <th className="py-2 pr-3">Algorithm</th>
                  <th className="py-2 pr-3">Hashrate to back</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody>
                {queue.unbacked_miners.map((miner) => (
                  <tr key={miner.id} className="border-b border-border-subtle/60">
                    <td className="py-3 pr-3">
                      <p className="font-medium">{miner.user_email}</p>
                      <p className="text-xs text-text-muted">{miner.miner_name || miner.sku_name}</p>
                    </td>
                    <td className="py-3 pr-3 font-mono text-xs">{miner.algorithm}</td>
                    <td className="py-3 pr-3 font-mono">{formatHashrate(miner.effective_hashrate_ths)}</td>
                    <td className="py-3 pr-3"><StatusPill status={miner.status} /></td>
                    <td className="py-3 text-right">
                      <Button
                        variant={selectedMinerId === miner.id ? 'primary' : 'secondary'}
                        className="!px-3 !py-1.5 !text-xs"
                        onClick={() => selectMiner(miner)}
                      >
                        {selectedMinerId === miner.id ? 'Selected' : 'Review mapping'}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="py-5 text-sm text-text-secondary">No incomplete legacy physical mappings are waiting for review.</p>
        )}
        {queue?.manual_review_required ? (
          <p className="mt-4 rounded-lg border border-border-subtle p-3 text-xs text-text-secondary">
            {queue.manual_review_required} contract(s) are excluded because they have pending reservations or expired terms.
            Resolve their order lifecycle or expiry status before changing physical backing.
          </p>
        ) : null}
      </Card>

      {selectedMiner ? (
        <Card>
          <CardHeader
            title="Review and replace physical backing"
            subtitle={`${selectedMiner.user_email} · ${selectedMiner.algorithm} · ${formatHashrate(selectedMiner.effective_hashrate_ths)} required`}
            action={<Button variant="secondary" onClick={() => setSelectedMinerId(null)}>Close</Button>}
          />
          {selectedMiner.current_rigs.length ? (
            <div className="mb-4 rounded-lg border border-border-subtle p-3">
              <p className="text-sm font-medium">Current recorded physical mapping</p>
              <p className="mt-1 text-xs text-text-muted">
                This mapping will be replaced atomically when the new exact-hashrate assignment is applied.
              </p>
              <div className="mt-3 space-y-2">
                {selectedMiner.current_rigs.map((rig) => (
                  <div key={rig.id} className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="text-text-secondary">
                      {rig.facility_code} · {rig.name} · {rig.serial_number} · {rig.status}
                    </span>
                    <span className="font-mono text-text-primary">
                      {formatHashrate(rig.allocated_hashrate_ths)}
                      {rig.conservative_legacy_claim ? ' · conservative legacy claim' : ''}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <p className="mb-4 text-xs text-text-muted">No previous physical rig mapping is recorded for this contract.</p>
          )}
          {candidatesLoading ? (
            <p className="py-4 text-sm text-text-secondary">Checking physical rig telemetry and available capacity…</p>
          ) : eligibleRigs.length ? (
            <form onSubmit={submitReconciliation} className="space-y-4">
              <div className="space-y-3">
                {drafts.map((draft, index) => {
                  const rig = eligibleRigs.find((item) => item.id === draft.rig_id)
                  const otherAssigned = drafts.reduce(
                    (total, row, rowIndex) => rowIndex === index ? total : total + asNumber(row.hashrate_ths),
                    0,
                  )
                  const rowRemaining = Math.max(0, requiredHashrate - otherAssigned)
                  return (
                    <div key={index} className="grid gap-3 rounded-lg border border-border-subtle p-3 md:grid-cols-[minmax(0,1fr)_12rem_auto]">
                      <div>
                        <label className="mb-1.5 block text-xs font-medium text-text-secondary">Physical rig</label>
                        <select
                          className="input"
                          value={draft.rig_id}
                          onChange={(event) => updateDraftRig(index, event.target.value)}
                          required
                        >
                          <option value="">Select eligible rig</option>
                          {eligibleRigs.filter((item) => item.id === draft.rig_id || !selectedRigIds.includes(item.id)).map((item) => (
                            <option key={item.id} value={item.id}>
                              {item.facility_code} · {item.name} · {item.serial_number} · {formatHashrate(item.available_hashrate_ths)} free
                            </option>
                          ))}
                        </select>
                        {rig ? (
                          <p className="mt-1 text-xs text-text-muted">
                            {rig.facility_name}, {rig.country} · measured {formatHashrate(rig.fresh_real_hashrate_ths)} · {rig.telemetry_source}
                          </p>
                        ) : null}
                      </div>
                      <div>
                        <label className="mb-1.5 block text-xs font-medium text-text-secondary">Hashrate to assign (TH/s)</label>
                        <input
                          className="input"
                          type="number"
                          min="0.000000000000000001"
                          max={Math.min(asNumber(rig?.available_hashrate_ths ?? '0'), rowRemaining)}
                          step="any"
                          value={draft.hashrate_ths}
                          disabled={!rig}
                          onChange={(event) => updateDraftHashrate(index, event.target.value)}
                          required
                        />
                        <p className="mt-1 text-xs text-text-muted">
                          {rig ? `Up to ${formatHashrate(rig.available_hashrate_ths)} available` : 'Select a rig first'}
                        </p>
                      </div>
                      <div className="flex items-end">
                        <Button type="button" variant="secondary" disabled={drafts.length <= 1} onClick={() => removeRigRow(index)}>
                          Remove
                        </Button>
                      </div>
                    </div>
                  )
                })}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-surface-2/50 p-3">
                <div>
                  <p className="text-sm font-medium">Allocated: {formatHashrate(String(allocatedHashrate))} / {formatHashrate(selectedMiner.effective_hashrate_ths)}</p>
                  <p className="text-xs text-text-muted">{formatHashrate(String(remainingHashrate))} TH/s remaining to assign</p>
                </div>
                <Button type="button" variant="secondary" onClick={addRigRow} disabled={!availableForDraft.length || remainingHashrate <= 0}>
                  Add another rig
                </Button>
              </div>

              <div>
                <label htmlFor="legacy-allocation-reason" className="mb-1.5 block text-sm font-medium text-text-secondary">
                  Reconciliation reason
                </label>
                <input
                  id="legacy-allocation-reason"
                  className="input"
                  maxLength={255}
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                  required
                />
                <p className="mt-1 text-xs text-text-muted">
                  The reason and exact rig/hashrate mapping are recorded in the staff audit log and customer miner timeline.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Button type="submit" loading={saving} disabled={saving || !allocationComplete || !reason.trim()}>
                  Apply replacement mapping
                </Button>
                <Badge tone={allocationComplete ? 'success' : 'warning'}>
                  {allocationComplete ? 'Hashrate fully matched' : 'Match the exact contracted TH/s'}
                </Badge>
              </div>
            </form>
          ) : (
            <p className="py-4 text-sm text-text-secondary">
              No matching online rig with sufficient verified free capacity is currently eligible for this contract.
            </p>
          )}
        </Card>
      ) : null}
    </div>
  )
}
