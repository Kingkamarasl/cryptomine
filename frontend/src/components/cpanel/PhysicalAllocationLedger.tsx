import { useCallback, useEffect, useState } from 'react'

import { cpanelApi, type PhysicalAllocationLedgerItem } from '../../lib/cpanel'
import { formatHashrate } from '../../lib/format'
import { Alert, Badge, Button, Card, CardHeader, SectionHeading } from '../ui'

const PAGE_SIZE = 25

function formatDate(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

function statusTone(status: string): 'success' | 'warning' | 'neutral' {
  if (status === 'active') return 'success'
  if (status === 'reserved') return 'warning'
  return 'neutral'
}

export function PhysicalAllocationLedger() {
  const [rows, setRows] = useState<PhysicalAllocationLedgerItem[]>([])
  const [status, setStatus] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [count, setCount] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const result = await cpanelApi.physicalAllocationLedger({
        status: status || undefined,
        search: search || undefined,
        page,
        page_size: PAGE_SIZE,
      })
      setRows(result.results)
      setCount(result.count)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load physical allocation history.')
    } finally {
      setLoading(false)
    }
  }, [page, search, status])

  useEffect(() => {
    void load()
  }, [load])

  const pageCount = Math.max(1, Math.ceil(count / PAGE_SIZE))

  function applySearch(event: React.FormEvent) {
    event.preventDefault()
    setPage(1)
    setSearch(searchInput.trim())
  }

  return (
    <div className="mt-6 space-y-6">
      <div>
        <SectionHeading title="Physical allocation ledger" />
        <p className="-mt-3 text-sm text-text-secondary">
          Read-only history of every rig capacity reservation, active customer backing and released allocation.
        </p>
      </div>

      {error ? <Alert tone="danger">{error}</Alert> : null}

      <Card>
        <CardHeader
          title="Allocation records"
          subtitle={`${count.toLocaleString()} record(s) · newest first`}
          action={<Button variant="secondary" onClick={() => void load()} loading={loading}>Refresh</Button>}
        />
        <form className="mb-4 flex flex-wrap items-end gap-3" onSubmit={applySearch}>
          <div className="min-w-[220px] flex-1">
            <label className="mb-1 block text-xs font-medium text-text-secondary" htmlFor="allocation-ledger-search">
              Search rig, facility, customer or miner
            </label>
            <input
              id="allocation-ledger-search"
              className="input w-full"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              placeholder="Rig name, serial, facility or email"
            />
          </div>
          <div className="min-w-[150px]">
            <label className="mb-1 block text-xs font-medium text-text-secondary" htmlFor="allocation-ledger-status">
              Allocation status
            </label>
            <select
              id="allocation-ledger-status"
              className="input w-full"
              value={status}
              onChange={(event) => { setStatus(event.target.value); setPage(1) }}
            >
              <option value="">All statuses</option>
              <option value="reserved">Reserved</option>
              <option value="active">Active</option>
              <option value="released">Released</option>
            </select>
          </div>
          <Button type="submit" variant="secondary">Search</Button>
        </form>

        {loading && rows.length === 0 ? <p className="py-8 text-center text-sm text-text-secondary">Loading allocation history…</p> : null}
        {!loading && rows.length === 0 ? <p className="py-8 text-center text-sm text-text-secondary">No allocation records match these filters.</p> : null}

        {rows.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1050px] text-left text-sm">
              <thead className="border-b border-border-subtle text-xs text-text-muted">
                <tr>
                  <th className="py-3 pr-4 font-medium">Physical rig</th>
                  <th className="py-3 pr-4 font-medium">Customer / contract</th>
                  <th className="py-3 pr-4 font-medium">Capacity</th>
                  <th className="py-3 pr-4 font-medium">Status</th>
                  <th className="py-3 pr-4 font-medium">Reserved until</th>
                  <th className="py-3 pr-4 font-medium">Activated / released</th>
                  <th className="py-3 font-medium">Release reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {rows.map((row) => (
                  <tr key={row.id} className="align-top">
                    <td className="py-3 pr-4">
                      <p className="font-medium text-text-primary">{row.rig_name}</p>
                      <p className="text-xs text-text-muted">{row.rig_serial_number}</p>
                      <p className="text-xs text-text-muted">{row.facility_code} · {row.facility_name} · {row.facility_country}</p>
                    </td>
                    <td className="py-3 pr-4">
                      <p className="text-text-primary">{row.miner_name || 'Unassigned reservation'}</p>
                      <p className="text-xs text-text-muted">{row.user_email || 'No customer assigned'}</p>
                      <p className="mt-1 text-xs text-text-muted">Unit {row.unit_index + 1}{row.order_id ? ` · Order ${row.order_id.slice(0, 8)}` : ' · Legacy backing'}</p>
                    </td>
                    <td className="py-3 pr-4 font-mono text-text-primary">{formatHashrate(row.hashrate_ths)} TH/s</td>
                    <td className="py-3 pr-4"><Badge tone={statusTone(row.status)}>{row.status}</Badge></td>
                    <td className="py-3 pr-4 text-xs text-text-secondary">{formatDate(row.reserved_until)}</td>
                    <td className="py-3 pr-4 text-xs text-text-secondary">
                      <div>{row.activated_at ? `Active: ${formatDate(row.activated_at)}` : 'Not activated'}</div>
                      <div>{row.released_at ? `Released: ${formatDate(row.released_at)}` : 'Not released'}</div>
                    </td>
                    <td className="max-w-[220px] whitespace-normal py-3 text-xs text-text-secondary">{row.release_reason || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}

        <div className="mt-4 flex items-center justify-between border-t border-border-subtle pt-4">
          <p className="text-xs text-text-muted">Page {page} of {pageCount}</p>
          <div className="flex gap-2">
            <Button size="sm" variant="secondary" disabled={page <= 1 || loading} onClick={() => setPage((value) => Math.max(1, value - 1))}>Previous</Button>
            <Button size="sm" variant="secondary" disabled={page >= pageCount || loading} onClick={() => setPage((value) => Math.min(pageCount, value + 1))}>Next</Button>
          </div>
        </div>
      </Card>
    </div>
  )
}
