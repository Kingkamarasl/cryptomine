/**
 * Customer announcements surface.
 *
 * Staff publish operational notices in /cpanel; this banner is where they
 * actually reach customers (audience-filtered server-side via /notices/).
 * Notices requiring acknowledgement stay until the customer acknowledges;
 * others can be dismissed for the session.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { api } from '../lib/api'
import { Alert, Button, type Tone } from './ui'

interface Notice {
  id: string
  title: string
  body: string
  severity: string
  pinned: boolean
  requires_acknowledgement: boolean
  publish_from: string
  acknowledged: boolean
}

const SEVERITY_TONE: Record<string, Tone> = {
  info: 'info',
  warning: 'warning',
  critical: 'danger',
  earnings_impact: 'warning',
}

export function AnnouncementsBanner() {
  const queryClient = useQueryClient()
  const [dismissed, setDismissed] = useState<Set<string>>(new Set())
  const [busyId, setBusyId] = useState<string | null>(null)

  const noticesQuery = useQuery({
    queryKey: ['notices'],
    queryFn: () => api.get<{ results: Notice[] }>('/notices/'),
    staleTime: 60_000,
  })

  const visible = (noticesQuery.data?.results ?? []).filter(
    (notice) => !notice.acknowledged && !dismissed.has(notice.id),
  )

  if (visible.length === 0) return null

  async function acknowledge(notice: Notice) {
    setBusyId(notice.id)
    try {
      await api.post(`/notices/${notice.id}/acknowledge/`, {})
      await queryClient.invalidateQueries({ queryKey: ['notices'] })
    } catch {
      setDismissed((current) => new Set(current).add(notice.id))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-3">
      {visible.map((notice) => (
        <Alert key={notice.id} tone={SEVERITY_TONE[notice.severity] ?? 'info'} title={notice.title}>
          <p className="whitespace-pre-line">{notice.body}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {notice.requires_acknowledgement ? (
              <Button variant="secondary" className="!px-3 !py-1.5 !text-xs" loading={busyId === notice.id} disabled={busyId === notice.id} onClick={() => void acknowledge(notice)}>
                I have read this
              </Button>
            ) : (
              <Button variant="secondary" className="!px-3 !py-1.5 !text-xs" onClick={() => setDismissed((current) => new Set(current).add(notice.id))}>
                Dismiss
              </Button>
            )}
          </div>
        </Alert>
      ))}
    </div>
  )
}
