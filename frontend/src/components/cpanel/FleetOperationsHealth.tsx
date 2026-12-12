import { useCallback, useEffect, useState } from 'react'

import { cpanelApi, type CpanelFleetOperations, type CpanelFleetOperationsFacility } from '../../lib/cpanel'
import { formatHashrate } from '../../lib/format'
import { Alert, Badge, Button, Card, CardHeader, SectionHeading } from '../ui'
import { StatusPill } from './primitives'

function formatDate(value: string | null): string {
  if (!value) return 'No sample recorded'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Invalid timestamp' : date.toLocaleString()
}

function Metric({ label, value, detail }: { label: string; value: number; detail?: string }) {
  return (
    <Card className="p-4">
      <p className="text-xs font-medium text-text-muted">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums text-text-primary">{value.toLocaleString()}</p>
      {detail ? <p className="mt-1 text-xs text-text-secondary">{detail}</p> : null}
    </Card>
  )
}

function FacilityPanel({ facility }: { facility: CpanelFleetOperationsFacility }) {
  const [expanded, setExpanded] = useState(true)
  const counts = facility.counts

  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold text-text-primary">{facility.code} · {facility.name}</h3>
            <StatusPill status={facility.status} />
          </div>
          <p className="mt-1 text-xs text-text-muted">{facility.country} · {counts.total} physical rig(s)</p>
        </div>
        <Button variant="secondary" onClick={() => setExpanded((value) => !value)}>
          {expanded ? 'Hide rigs' : 'Show rigs'}
        </Button>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
        <div><p className="text-xs text-text-muted">Online</p><p className="font-semibold text-text-primary">{counts.online}</p></div>
        <div><p className="text-xs text-text-muted">Degraded</p><p className="font-semibold text-text-primary">{counts.degraded}</p></div>
        <div><p className="text-xs text-text-muted">Offline</p><p className="font-semibold text-text-primary">{counts.offline}</p></div>
        <div><p className="text-xs text-text-muted">Real telemetry fresh</p><p className="font-semibold text-text-primary">{counts.real_telemetry_fresh}</p></div>
        <div><p className="text-xs text-text-muted">Simulator latest</p><p className="font-semibold text-text-primary">{counts.simulator_latest}</p></div>
        <div><p className="text-xs text-text-muted">Collector errors</p><p className="font-semibold text-text-primary">{counts.collector_errors}</p></div>
      </div>

      {facility.active_maintenance_windows > 0 ? (
        <Alert tone="warning">{facility.active_maintenance_windows} active facility maintenance window(s).</Alert>
      ) : null}

      {expanded ? (
        <div className="mt-4 overflow-x-auto">
          {facility.rigs.length === 0 ? (
            <p className="py-4 text-sm text-text-muted">No rigs registered at this facility.</p>
          ) : (
            <table className="w-full min-w-[900px] text-left text-sm">
              <thead className="border-b border-border-subtle text-xs text-text-muted">
                <tr>
                  <th className="py-2 pr-3 font-medium">Rig</th>
                  <th className="py-2 pr-3 font-medium">Status</th>
                  <th className="py-2 pr-3 font-medium">Latest source</th>
                  <th className="py-2 pr-3 font-medium">Last telemetry</th>
                  <th className="py-2 pr-3 font-medium">Collector</th>
                  <th className="py-2 font-medium">Maintenance</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {facility.rigs.map((rig) => (
                  <tr key={rig.id} className="align-top">
                    <td className="py-3 pr-3">
                      <p className="font-medium text-text-primary">{rig.name}</p>
                      <p className="text-xs text-text-muted">{rig.serial_number} · {rig.algorithm}</p>
                      <p className="mt-1 text-xs font-mono text-text-secondary">{formatHashrate(rig.measured_hashrate_ths)} TH/s measured</p>
                    </td>
                    <td className="py-3 pr-3"><StatusPill status={rig.status} /></td>
                    <td className="py-3 pr-3">
                      {rig.real_telemetry_fresh ? (
                        <Badge tone="success">Real · fresh</Badge>
                      ) : rig.telemetry_source === 'simulator' ? (
                        <Badge tone="warning">Simulator</Badge>
                      ) : (
                        <Badge tone="danger">Stale / missing</Badge>
                      )}
                      <p className="mt-1 text-xs text-text-muted">{rig.telemetry_source || 'No source'}</p>
                    </td>
                    <td className="py-3 pr-3 text-xs text-text-secondary">{formatDate(rig.telemetry_recorded_at)}</td>
                    <td className="py-3 pr-3">
                      <Badge tone={rig.collector_status === 'ok' ? 'success' : rig.collector_status === 'error' ? 'danger' : 'neutral'}>
                        {rig.collector_status}
                      </Badge>
                      {rig.collector_error ? <p className="mt-1 max-w-[220px] text-xs text-text-secondary">{rig.collector_error}</p> : null}
                    </td>
                    <td className="py-3">
                      {rig.active_maintenance ? <Badge tone="warning">Active</Badge> : <span className="text-xs text-text-muted">None</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : null}
    </Card>
  )
}

export function FleetOperationsHealth() {
  const [data, setData] = useState<CpanelFleetOperations | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await cpanelApi.fleetOperations())
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load fleet operations health.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const totals = data?.totals

  return (
    <div className="mt-6 space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <SectionHeading title="Fleet operations health" />
          <p className="-mt-3 text-sm text-text-secondary">
            Facility health, real collector telemetry and maintenance visibility. Simulator samples never count as real telemetry.
          </p>
        </div>
        <Button variant="secondary" onClick={() => void load()} loading={loading}>Refresh</Button>
      </div>

      {error ? <Alert tone="danger">{error}</Alert> : null}
      {data ? (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <Metric label="Facilities" value={totals?.facilities ?? 0} />
            <Metric label="Physical rigs" value={totals?.rigs ?? 0} />
            <Metric label="Online" value={totals?.online ?? 0} />
            <Metric label="Fresh real telemetry" value={totals?.real_telemetry_fresh ?? 0} detail={`Within ${data.telemetry_freshness_minutes} minutes`} />
            <Metric label="Simulator latest" value={totals?.simulator_latest ?? 0} />
            <Metric label="Collector errors" value={totals?.collector_errors ?? 0} />
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-text-muted">
            <span>Generated {formatDate(data.generated_at)}</span>
            <span>{totals?.active_maintenance_windows ?? 0} active maintenance window(s) across facilities</span>
          </div>
          {data.facilities.length ? (
            <div className="space-y-4">
              {data.facilities.map((facility) => <FacilityPanel key={facility.id} facility={facility} />)}
            </div>
          ) : (
            <Card className="p-6 text-center text-sm text-text-secondary">
              No facilities registered. Add real facilities and rig records before enabling customer capacity.
            </Card>
          )}
        </>
      ) : loading ? (
        <Card className="p-6 text-center text-sm text-text-secondary">Loading physical fleet health…</Card>
      ) : null}
    </div>
  )
}
