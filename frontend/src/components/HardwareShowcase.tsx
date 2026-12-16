/**
 * ASIC / GPU / CPU hardware-class comparison.
 *
 * Figures are indicative class characteristics compiled from manufacturers'
 * published specifications. Individual models and configured algorithms vary
 * widely, so every panel states that it is a class illustration - never a quote,
 * a live availability figure or an earnings promise.
 */
import { useState } from 'react'

import {
  HARDWARE_PROFILES,
  type HardwareClass,
  type HardwareProfile,
} from '../lib/hardware'
import { Badge, Button, Card } from './ui'

const FILTERS: { id: 'all' | HardwareClass; label: string }[] = [
  { id: 'all', label: 'All classes' },
  { id: 'asic', label: 'ASIC' },
  { id: 'gpu', label: 'GPU' },
  { id: 'cpu', label: 'CPU' },
]

const COMPARISON = [
  {
    label: 'Primary strength',
    asic: 'Maximum hashrate per watt',
    gpu: 'Algorithm flexibility and resale value',
    cpu: 'Ubiquity and infrastructure roles',
  },
  {
    label: 'Typical unit',
    asic: '100–400 TH/s appliance',
    gpu: '6–12 card rig',
    cpu: '1U / tower node',
  },
  {
    label: 'Power draw',
    asic: '3–5 kW',
    gpu: '1.5–3.6 kW',
    cpu: '100–400 W',
  },
  {
    label: 'Efficiency',
    asic: '14–22 J/TH',
    gpu: 'Memory-bandwidth bound',
    cpu: 'Cache and memory bound',
  },
  {
    label: 'Algorithm change',
    asic: 'Not repurposable',
    gpu: 'Retargetable',
    cpu: 'Retargetable',
  },
]

function ProfileCard({ profile, compact }: { profile: HardwareProfile; compact: boolean }) {
  return (
    <Card as="article" className="flex flex-col overflow-hidden">
      <div className="relative -mx-5 -mt-5 mb-4 border-b border-border-subtle bg-surface-2/60">
        <img src={profile.image} alt={`${profile.label} hardware illustration`} className="aspect-video w-full object-cover" loading="lazy" />
        <div className="absolute bottom-3 left-4 flex flex-wrap items-center gap-2">
          <Badge tone="info">{profile.label}</Badge>
          <Badge tone="neutral">{profile.tagline}</Badge>
        </div>
      </div>

      <div className="flex items-start justify-between gap-2">
        <h3 className="text-base font-semibold text-text-primary">{profile.label} profile</h3>
      </div>
      <p className="mt-1 text-xs text-text-muted">{profile.algorithm}</p>
      <p className="mt-3 text-sm leading-relaxed text-text-secondary">{profile.summary}</p>

      <dl className="mt-4 grid grid-cols-3 gap-2 border-y border-border-subtle py-3 text-xs">
        <div>
          <dt className="text-text-muted">Class hashrate</dt>
          <dd className="mt-0.5 font-semibold text-text-primary">{profile.classHashrate}</dd>
        </div>
        <div>
          <dt className="text-text-muted">Power</dt>
          <dd className="mt-0.5 font-semibold text-text-primary">{profile.classPower}</dd>
        </div>
        <div>
          <dt className="text-text-muted">Efficiency</dt>
          <dd className="mt-0.5 font-semibold text-text-primary">{profile.classEfficiency}</dd>
        </div>
      </dl>

      <div className="mt-3">
        <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Reference hardware</p>
        <ul className="mt-2 space-y-2">
          {profile.models.map((model) => (
            <li key={model.model} className="rounded-lg border border-border-subtle bg-surface-2/30 px-3 py-2">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <p className="text-sm font-medium text-text-primary">
                  {model.model} <span className="text-xs font-normal text-text-muted">· {model.maker}</span>
                </p>
                <p className="font-mono text-xs text-accent-400">{model.performance}</p>
              </div>
              <p className="mt-0.5 font-mono text-xs text-text-secondary">{model.power}</p>
              {!compact ? <p className="mt-1 text-xs leading-relaxed text-text-muted">{model.detail}</p> : null}
            </li>
          ))}
        </ul>
      </div>

      <div className="mt-3 rounded-lg border border-border-subtle px-3 py-2 text-xs">
        <span className="text-text-muted">Best fit: </span>
        <span className="text-text-secondary">{profile.bestFor}</span>
      </div>

      {!compact ? (
        <div className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
          <div>
            <p className="font-medium text-accent-400">Strengths</p>
            <ul className="mt-1 space-y-1 text-text-secondary">
              {profile.strengths.map((item) => <li key={item}>· {item}</li>)}
            </ul>
          </div>
          <div>
            <p className="font-medium text-warn-400">Limits</p>
            <ul className="mt-1 space-y-1 text-text-secondary">
              {profile.limits.map((item) => <li key={item}>· {item}</li>)}
            </ul>
          </div>
        </div>
      ) : null}
    </Card>
  )
}

export function HardwareShowcase({ compact = false }: { compact?: boolean }) {
  const [filter, setFilter] = useState<'all' | HardwareClass>('all')
  const visible = filter === 'all' ? HARDWARE_PROFILES : HARDWARE_PROFILES.filter((profile) => profile.id === filter)

  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-text-primary">Hardware classes</h2>
          <p className="mt-1 max-w-2xl text-sm text-text-secondary">
            Virtual contracts are modelled on real ASIC, GPU and CPU operating profiles, including reference models,
            power draw and efficiency. Contracted hashrate is a normalised virtual allocation; the figures below
            describe the equipment class, not a one-to-one benchmark.
          </p>
        </div>
        <Badge tone="neutral">Indicative class figures</Badge>
      </div>

      <div className="mt-4 flex flex-wrap gap-2" role="group" aria-label="Filter hardware classes">
        {FILTERS.map((item) => (
          <Button
            key={item.id}
            type="button"
            variant={filter === item.id ? 'primary' : 'secondary'}
            className="!px-3 !py-1.5 !text-xs"
            aria-pressed={filter === item.id}
            onClick={() => setFilter(item.id)}
          >
            {item.label}
          </Button>
        ))}
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        {visible.map((profile) => (
          <ProfileCard key={profile.id} profile={profile} compact={compact} />
        ))}
      </div>

      <Card className="mt-4 overflow-hidden">
        <p className="text-sm font-semibold text-text-primary">At a glance</p>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[40rem] text-left text-sm">
            <thead>
              <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                <th scope="col" className="py-2.5 pr-4 font-medium">Operating trait</th>
                <th scope="col" className="py-2.5 pr-4 font-medium">ASIC</th>
                <th scope="col" className="py-2.5 pr-4 font-medium">GPU rig</th>
                <th scope="col" className="py-2.5 font-medium">CPU node</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-subtle">
              {COMPARISON.map((row) => (
                <tr key={row.label}>
                  <th scope="row" className="py-2.5 pr-4 font-medium text-text-secondary">{row.label}</th>
                  <td className="py-2.5 pr-4 text-text-secondary">{row.asic}</td>
                  <td className="py-2.5 pr-4 text-text-secondary">{row.gpu}</td>
                  <td className="py-2.5 text-text-secondary">{row.cpu}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}
