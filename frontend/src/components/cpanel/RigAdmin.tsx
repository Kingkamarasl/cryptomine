/**
 * Staff fleet rig administration.
 *
 * Lists physical rigs with their simulated operating state and latest
 * telemetry, and lets staff update operating controls (eco/normal/turbo,
 * fan curve, thermal limit) and inject or clear faults. Every mutation is
 * audited through StaffAction and recorded as a rig event.
 */
import { useCallback, useEffect, useState } from 'react'

import { cpanelApi, type CpanelRig, type CpanelRigControlParams, type CpanelRigFaultParams } from '../../lib/cpanel'
import { Alert, Badge, Button, Card, CardHeader, SectionHeading } from '../ui'
import { SkeletonRows, StatusPill } from './primitives'

const OPERATING_MODES = ['eco', 'normal', 'turbo'] as const
const FAN_MODES = ['auto', 'manual', 'max'] as const
const RIG_STATUSES = ['online', 'offline', 'degraded', 'maintenance', 'retired'] as const
const FAULT_STATES = ['none', 'thermal', 'performance', 'board'] as const

interface RigAdminProps {
  search?: string
}

interface ControlForm {
  operating_mode: string
  fan_mode: string
  manual_fan_pct: string
  temp_limit_c: string
  reason: string
}

interface FaultForm {
  fault_state: string
  fault_board: string
  fault_details: string
  reason: string
}

function emptyControlForm(rig: CpanelRig): ControlForm {
  return {
    operating_mode: rig.operating_mode,
    fan_mode: rig.fan_mode,
    manual_fan_pct: String(rig.manual_fan_pct),
    temp_limit_c: String(rig.temp_limit_c),
    reason: 'Staff adjustment',
  }
}

function emptyFaultForm(): FaultForm {
  return { fault_state: 'none', fault_board: '', fault_details: '', reason: 'Staff adjustment' }
}

export function RigAdmin({ search = '' }: RigAdminProps) {
  const [rigs, setRigs] = useState<CpanelRig[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [statusFilter, setStatusFilter] = useState('')
  const [facilityFilter, setFacilityFilter] = useState('')
  const [algorithmFilter, setAlgorithmFilter] = useState('')
  const [searchInput, setSearchInput] = useState(search)

  const [editingRigId, setEditingRigId] = useState<string | null>(null)
  const [controlForm, setControlForm] = useState<ControlForm | null>(null)
  const [controlSaving, setControlSaving] = useState<string | null>(null)

  const [faultRigId, setFaultRigId] = useState<string | null>(null)
  const [faultForm, setFaultForm] = useState<FaultForm | null>(null)
  const [faultSaving, setFaultSaving] = useState<string | null>(null)

  const loadRigs = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await cpanelApi.rigs({
        status: statusFilter || undefined,
        facility: facilityFilter || undefined,
        algorithm: algorithmFilter || undefined,
        search: searchInput || undefined,
      })
      setRigs(data)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load rigs.')
    } finally {
      setLoading(false)
    }
  }, [statusFilter, facilityFilter, algorithmFilter, searchInput])

  useEffect(() => {
    const handle = window.setTimeout(() => void loadRigs(), 0)
    return () => window.clearTimeout(handle)
  }, [loadRigs])

  const facilities = Array.from(new Set(rigs.flatMap((r) => (r.facility_code ? [r.facility_code] : [])))).sort()
  const algorithms = Array.from(new Set(rigs.map((r) => r.algorithm))).sort()

  function openControls(rig: CpanelRig) {
    setEditingRigId(rig.id)
    setControlForm(emptyControlForm(rig))
    setFaultRigId(null)
    setFaultForm(null)
  }

  function openFault(rig: CpanelRig) {
    setFaultRigId(rig.id)
    setFaultForm(emptyFaultForm())
    setEditingRigId(null)
    setControlForm(null)
  }

  function closeEditors() {
    setEditingRigId(null)
    setControlForm(null)
    setFaultRigId(null)
    setFaultForm(null)
  }

  async function saveControls(event: React.FormEvent) {
    event.preventDefault()
    if (!controlForm || !editingRigId) return
    setControlSaving(editingRigId)
    setError(null)
    try {
      const payload: CpanelRigControlParams = {
        operating_mode: controlForm.operating_mode as CpanelRigControlParams['operating_mode'],
        fan_mode: controlForm.fan_mode as CpanelRigControlParams['fan_mode'],
        manual_fan_pct: Number(controlForm.manual_fan_pct),
        temp_limit_c: Number(controlForm.temp_limit_c),
        reason: controlForm.reason.trim(),
      }
      const updated = await cpanelApi.updateRigControls(editingRigId, payload)
      setRigs((current) => current.map((r) => (r.id === updated.id ? updated : r)))
      setNotice(`Controls updated for rig ${updated.name}.`)
      closeEditors()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not update rig controls.')
    } finally {
      setControlSaving(null)
    }
  }

  async function saveFault(event: React.FormEvent) {
    event.preventDefault()
    if (!faultForm || !faultRigId) return
    setFaultSaving(faultRigId)
    setError(null)
    try {
      const payload: CpanelRigFaultParams = {
        fault_state: faultForm.fault_state as CpanelRigFaultParams['fault_state'],
        fault_board: faultForm.fault_board ? Number(faultForm.fault_board) : null,
        fault_details: faultForm.fault_details.trim(),
        reason: faultForm.reason.trim(),
      }
      const updated = await cpanelApi.injectRigFault(faultRigId, payload)
      setRigs((current) => current.map((r) => (r.id === updated.id ? updated : r)))
      setNotice(`Fault state set to "${updated.fault_state}" for rig ${updated.name}.`)
      closeEditors()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not update rig fault state.')
    } finally {
      setFaultSaving(null)
    }
  }

  const filteredRigs = rigs.filter((rig) => {
    if (statusFilter && rig.status !== statusFilter) return false
    if (facilityFilter && rig.facility_code !== facilityFilter) return false
    if (algorithmFilter && rig.algorithm !== algorithmFilter) return false
    return true
  })

  return (
    <div className="mt-6 space-y-6">
      <div>
        <SectionHeading title="Fleet rigs" />
        <p className="-mt-3 text-sm text-text-secondary">Physical rigs, collector provenance and customer capacity allocations</p>
      </div>

      {error ? <Alert tone="danger">{error}</Alert> : null}
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <Card>
        <CardHeader title="Rig fleet" subtitle={`${filteredRigs.length} rig(s)`} />
        <form
          className="mb-4 flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            void loadRigs()
          }}
        >
          <div>
            <label htmlFor="rigs-search" className="mb-1.5 block text-sm font-medium text-text-secondary">
              Search name / serial
            </label>
            <input
              id="rigs-search"
              className="input max-w-sm"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              placeholder="Search name or serial number"
            />
          </div>
          <div>
            <label htmlFor="rigs-status" className="mb-1.5 block text-sm font-medium text-text-secondary">
              Status
            </label>
            <select
              id="rigs-status"
              className="input"
              value={statusFilter}
              onChange={(event) => { setStatusFilter(event.target.value) }}
            >
              <option value="">Any status</option>
              {RIG_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {status}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="rigs-facility" className="mb-1.5 block text-sm font-medium text-text-secondary">
              Facility
            </label>
            <select
              id="rigs-facility"
              className="input"
              value={facilityFilter}
              onChange={(event) => { setFacilityFilter(event.target.value) }}
            >
              <option value="">Any facility</option>
              {facilities.map((code) => (
                <option key={code} value={code}>
                  {code}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="rigs-algorithm" className="mb-1.5 block text-sm font-medium text-text-secondary">
              Algorithm
            </label>
            <select
              id="rigs-algorithm"
              className="input"
              value={algorithmFilter}
              onChange={(event) => { setAlgorithmFilter(event.target.value) }}
            >
              <option value="">Any algorithm</option>
              {algorithms.map((algo) => (
                <option key={algo} value={algo}>
                  {algo}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" loading={loading}>Filter</Button>
          <Button type="button" variant="secondary" onClick={() => void loadRigs()} loading={loading}>
            Refresh
          </Button>
        </form>

        {loading && filteredRigs.length === 0 ? (
          <SkeletonRows rows={5} />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-border-subtle">
                  <th className="pb-3 text-text-secondary">Rig</th>
                  <th className="pb-3 text-text-secondary">Facility</th>
                  <th className="pb-3 text-text-secondary">Algorithm</th>
                  <th className="pb-3 text-text-secondary">Status</th>
                  <th className="pb-3 text-text-secondary">Mode</th>
                  <th className="pb-3 text-text-secondary">Fan</th>
                  <th className="pb-3 text-text-secondary">Temp limit</th>
                  <th className="pb-3 text-text-secondary">Fault</th>
                  <th className="pb-3 text-text-secondary">Collector</th>
                  <th className="pb-3 text-text-secondary">Hashrate</th>
                  <th className="pb-3 text-text-right text-text-secondary">Allocated miners</th>
                  <th className="pb-3 text-text-right text-text-secondary">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredRigs.map((rig) => (
                  <tr key={rig.id} className="border-b border-border-subtle/50 hover:bg-surface-2/40">
                    <td className="py-3">
                      <div className="font-medium text-text-primary">{rig.name}</div>
                      <div className="text-xs text-text-muted">{rig.serial_number}</div>
                      {rig.fault_state !== 'none' && (
                        <Badge tone="danger" className="mt-1.5">{rig.fault_state.toUpperCase()}</Badge>
                      )}
                    </td>
                    <td className="py-3 text-text-secondary">
                      {rig.facility_code ?? '—'}
                    </td>
                    <td className="py-3 text-text-secondary font-mono">{rig.algorithm}</td>
                    <td className="py-3">
                      <StatusPill status={rig.status} />
                    </td>
                    <td className="py-3 text-text-secondary">{rig.operating_mode}</td>
                    <td className="py-3 text-text-secondary">{rig.fan_mode}</td>
                    <td className="py-3 text-text-secondary">{rig.temp_limit_c} °C</td>
                    <td className="py-3">
                      {rig.fault_state !== 'none' ? (
                        <Badge tone="warning">{rig.fault_state}</Badge>
                      ) : (
                        <span className="text-text-muted">—</span>
                      )}
                    </td>
                    <td className="py-3 text-text-secondary">
                      <div>
                        {rig.collector_url
                          ? 'HTTP poll'
                          : rig.telemetry_secret_configured
                            ? 'Push agent'
                            : 'Simulator'}
                      </div>
                      {rig.last_collector_status ? (
                        <div className="text-xs text-text-muted">
                          {rig.last_collector_status}
                          {rig.last_collector_at
                            ? ` · ${new Date(rig.last_collector_at).toLocaleTimeString()}`
                            : ''}
                        </div>
                      ) : null}
                      {rig.last_collector_status === 'error' && rig.last_collector_error ? (
                        <div className="max-w-44 truncate text-xs text-danger-400" title={rig.last_collector_error}>
                          {rig.last_collector_error}
                        </div>
                      ) : null}
                    </td>
                    <td className="py-3 text-text-primary font-mono">
                      <div>{rig.measured_hashrate_ths} TH/s measured</div>
                      <div className="mt-1 text-[10px] font-sans text-text-muted">
                        {rig.active_allocated_hashrate_ths} active · {rig.reserved_hashrate_ths} reserved TH/s
                      </div>
                    </td>
                    <td className="py-3 text-text-right text-text-secondary">
                      {rig.allocated_miner_count}
                    </td>
                    <td className="py-3 text-text-right">
                      {rig.id === editingRigId ? null : (
                        <Button
                          variant="ghost"
                          className="!px-2 !py-1 !text-xs mr-1"
                          onClick={() => openControls(rig)}
                          disabled={controlSaving !== null || faultSaving !== null}
                        >
                          Controls
                        </Button>
                      )}
                      {rig.id === faultRigId ? null : (
                        <Button
                          variant="ghost"
                          className="!px-2 !py-1 !text-xs"
                          onClick={() => openFault(rig)}
                          disabled={controlSaving !== null || faultSaving !== null}
                        >
                          Fault
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {editingRigId && controlForm ? (
        <Card className="border-amber-500/30">
          <CardHeader
            title="Rig operating controls"
            subtitle={controlForm ? `Mode · fan · thermal limit for rig ${editingRigId.slice(-8)}` : undefined}
            action={
              <Button variant="secondary" onClick={closeEditors}>
                Cancel
              </Button>
            }
          />
          <form onSubmit={saveControls} className="p-4 space-y-4">
            <div className="grid gap-4 sm:grid-cols-3">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Operating mode</label>
                <select
                  className="input"
                  value={controlForm.operating_mode}
                  onChange={(event) => setControlForm((f) => f && { ...f, operating_mode: event.target.value })}
                  disabled={controlSaving === editingRigId}
                >
                  {OPERATING_MODES.map((mode) => (
                    <option key={mode} value={mode}>
                      {mode.toUpperCase()}
                    </option>
                  ))}
                </select>
                <p className="text-[10px] text-text-muted mt-1">
                  eco: −28% hash / −24% power · turbo: +18% hash / +27% power
                </p>
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Fan control</label>
                <select
                  className="input"
                  value={controlForm.fan_mode}
                  onChange={(event) => setControlForm((f) => f && { ...f, fan_mode: event.target.value })}
                  disabled={controlSaving === editingRigId}
                >
                  {FAN_MODES.map((mode) => (
                    <option key={mode} value={mode}>
                      {mode.toUpperCase()}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Manual fan %</label>
                <input
                  className="input"
                  type="number"
                  min={20}
                  max={100}
                  value={controlForm.manual_fan_pct}
                  onChange={(event) => setControlForm((f) => f && { ...f, manual_fan_pct: event.target.value })}
                  disabled={controlSaving === editingRigId}
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Temp limit (°C)</label>
                <input
                  className="input"
                  type="number"
                  min={75}
                  max={105}
                  value={controlForm.temp_limit_c}
                  onChange={(event) => setControlForm((f) => f && { ...f, temp_limit_c: event.target.value })}
                  disabled={controlSaving === editingRigId}
                />
              </div>
              <div className="sm:col-span-3">
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Reason</label>
                <input
                  className="input"
                  maxLength={255}
                  value={controlForm.reason}
                  onChange={(event) => setControlForm((f) => f && { ...f, reason: event.target.value })}
                  placeholder="Why are these controls changing?"
                  disabled={controlSaving === editingRigId}
                  required
                />
              </div>
            </div>
            <div className="flex flex-wrap gap-2 mt-2">
              <Button type="submit" loading={controlSaving === editingRigId} disabled={controlSaving === editingRigId}>
                Save controls
              </Button>
            </div>
          </form>
        </Card>
      ) : null}

      {faultRigId && faultForm ? (
        <Card className="border-warn-500/30">
          <CardHeader
            title="Fault injection"
            subtitle={`Simulated fault for rig ${faultRigId.slice(-8)}`}
            action={
              <Button variant="secondary" onClick={closeEditors}>
                Cancel
              </Button>
            }
          />
          <form onSubmit={saveFault} className="p-4 space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Fault state</label>
                <select
                  className="input"
                  value={faultForm.fault_state}
                  onChange={(event) => setFaultForm((f) => f && { ...f, fault_state: event.target.value })}
                  disabled={faultSaving === faultRigId}
                >
                  {FAULT_STATES.map((state) => (
                    <option key={state} value={state}>
                      {state === 'none' ? 'Clear fault' : state.charAt(0).toUpperCase() + state.slice(1)}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Hashboard index</label>
                <input
                  className="input"
                  type="number"
                  min={0}
                  max={2}
                  value={faultForm.fault_board}
                  onChange={(event) => setFaultForm((f) => f && { ...f, fault_board: event.target.value })}
                  disabled={faultSaving === faultRigId}
                  placeholder="0, 1 or 2"
                />
                <p className="text-[10px] text-text-muted mt-1">Only used when fault state is "board".</p>
              </div>
              <div className="sm:col-span-2">
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Fault details</label>
                <input
                  className="input"
                  maxLength={255}
                  value={faultForm.fault_details}
                  onChange={(event) => setFaultForm((f) => f && { ...f, fault_details: event.target.value })}
                  disabled={faultSaving === faultRigId}
                  placeholder="e.g. Hashboard 01 thermal sensor failure"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="mb-1.5 block text-sm font-medium text-text-secondary">Reason</label>
                <input
                  className="input"
                  maxLength={255}
                  value={faultForm.reason}
                  onChange={(event) => setFaultForm((f) => f && { ...f, reason: event.target.value })}
                  disabled={faultSaving === faultRigId}
                  placeholder="Why is this fault being injected?"
                  required
                />
              </div>
            </div>
            <div className="flex flex-wrap gap-2 mt-2">
              <Button
                variant="danger"
                type="submit"
                loading={faultSaving === faultRigId}
                disabled={faultSaving === faultRigId}
              >
                Apply fault state
              </Button>
            </div>
          </form>
        </Card>
      ) : null}

      <div className="border border-[#69502c] bg-[#211b13] p-3 rounded text-[11px] text-[#cbbda7]">
        Every control change and fault injection is recorded in the staff audit
        log and on the rig's event timeline. Faults persist until cleared; a
        rig cannot be powered back on until it has cooled below its restart
        threshold.
      </div>
    </div>
  )
}
