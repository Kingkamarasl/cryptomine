/**
 * A single virtual miner: live performance, installed upgrades and the shop.
 *
 * The sandbox path now runs a client-side physics simulation modelled on the
 * Antminer X9 Professional Simulator (power/heat/fan/temperature/hashrate
 * derating, thermal shutdown, accepted/rejected shares, energy accumulation).
 * Every frame recomputes rig state from wall-clock dt, so the numbers behave
 * like a real machine: eco/normal/turbo profiles, thermal derating above
 * 78°C, hard shutdown at the temp limit, fan curves, share rolls and rare
 * block events.
 *
 * Nothing here is real mining. The persistent banner labels every figure as
 * simulated, and the JSON export carries the same notice.
 */
import { useEffect, useRef, useState, useCallback } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'

import {
  IconArrowLeft,
  IconChip,
  IconExport,
} from '../components/icons'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  KeyValue,
  SectionHeading,
  SandboxBanner,
} from '../components/ui'
import { api } from '../lib/api'
import { SANDBOX_MINERS } from '../lib/sandbox'
import {
  formatHashrate,
  formatPower,
  formatPercent,
  timeAgo,
} from '../lib/format'
import { classifyAlgorithm, hardwareImage, hardwareProfile } from '../lib/hardware'
import { isUuid } from '../lib/ids'

import { useAuthStore } from '../stores/auth'

const STAGE_VIEWS: ReadonlyArray<'front' | 'rear' | 'left' | 'top' | 'iso'> = [
  'front',
  'rear',
  'left',
  'top',
  'iso',
];

const MINING_MODES: ReadonlyArray<'eco' | 'normal' | 'turbo'> = [
  'eco',
  'normal',
  'turbo',
];

// ---------------------------------------------------------------------------
// Client-side simulation (sandbox mode)
// ---------------------------------------------------------------------------

const MODES: Record<string, { hash: number; power: number; heat: number }> = {
  eco: { hash: 0.72, power: 0.76, heat: 0.82 },
  normal: { hash: 1.0, power: 1.0, heat: 1.0 },
  turbo: { hash: 1.18, power: 1.27, heat: 1.38 },
}

const IDLE_LOAD = 0.38
const DERATE_THRESHOLD_C = 78
const DERATE_SLOPE = 0.018
const MIN_DERATE = 0.45
const SHARE_RATE_PER_TH = 0.32
const ACCEPT_PROBABILITY = 0.992
const BLOCK_PROB_PER_TH_PER_S = 0.000025
const FAN_MAX_RPM = 6500
const BOARD_OFFSETS_C = [1.8, -1.1, 0.7]
const FAULT_TEMP_BONUS_C = 13

interface SimConfig {
  nominalTH: number
  nominalW: number
  mode: 'eco' | 'normal' | 'turbo'
  ambient: number
  fanMode: 'auto' | 'manual' | 'max'
  manualFan: number
  tempLimit: number
  costPerKwh: number
  powerLimit: number // percent
  frequency: number // MHz, 400-850
  voltage: number // centivolts, 85-125 (110 = 1.10 V)
  difficulty: number // network difficulty scaling factor
  blockReward: number // coin reward per block
  blockTime: number // seconds per block
}

type SimEventClass = 'info' | 'ok' | 'warn' | 'bad'

interface SimEvent {
  time: string
  message: string
  cls: SimEventClass
}

interface SimState {
  on: boolean
  paused: boolean
  fault: boolean
  pool: 'idle' | 'connecting' | 'connected' | 'fault'
  mode: string
  ambient: number
  temp: number
  boards: number[]
  exhaust: number
  fan: number
  hash: number
  power: number
  energy: number
  uptime: number
  accepted: number
  rejected: number
  blocks: number
  coin: number
  hashHist: number[]
  tempHist: number[]
  events: SimEvent[]
  cover: boolean
  boardFault: number
  last: number
  simTime: number
  shareAccumulator: number
  poolTimer: number
  historyTimer: number
}

const DEFAULT_CONFIG: SimConfig = {
  nominalTH: 100,
  nominalW: 3000,
  mode: 'normal',
  ambient: 25,
  fanMode: 'auto',
  manualFan: 75,
  tempLimit: 90,
  costPerKwh: 0.15,
  powerLimit: 100,
  frequency: 600,
  voltage: 110,
  difficulty: 1_000, // network difficulty scaling factor
  blockReward: 3.125, // coin reward per block
  blockTime: 600, // seconds per block (10 minutes)
}

const SIM_CONFIG_STORAGE_KEY = 'cryptomine-sim-config'
const SIM_STATE_STORAGE_KEY = 'cryptomine-sim-state'

function loadSimConfig(minerTH: number, minerW: number): SimConfig {
  const base: SimConfig = {
    ...DEFAULT_CONFIG,
    nominalTH: minerTH || DEFAULT_CONFIG.nominalTH,
    nominalW: minerW || DEFAULT_CONFIG.nominalW,
  }
  try {
    const raw = localStorage.getItem(SIM_CONFIG_STORAGE_KEY)
    if (!raw) return base
    const saved = JSON.parse(raw) as Partial<SimConfig>
    const merged: SimConfig = { ...base, ...saved }
    merged.nominalTH = clamp(Number(merged.nominalTH) || base.nominalTH, 0.1, 1000)
    merged.nominalW = clamp(Number(merged.nominalW) || base.nominalW, 100, 100000)
    merged.frequency = clamp(Number(merged.frequency) || 600, 400, 850)
    merged.voltage = clamp(Number(merged.voltage) || 110, 85, 125)
    merged.powerLimit = clamp(Number(merged.powerLimit) || 100, 50, 120)
    merged.tempLimit = clamp(Number(merged.tempLimit) || 90, 75, 105)
    merged.ambient = clamp(Number(merged.ambient) || 25, 5, 45)
    merged.manualFan = clamp(Number(merged.manualFan) || 75, 20, 100)
    merged.costPerKwh = Math.max(0, Number(merged.costPerKwh) || 0)
    merged.difficulty = Math.max(1, Number(merged.difficulty) || DEFAULT_CONFIG.difficulty)
    merged.blockReward = Math.max(0, Number(merged.blockReward) || DEFAULT_CONFIG.blockReward)
    merged.blockTime = Math.max(1, Number(merged.blockTime) || DEFAULT_CONFIG.blockTime)
    if (!['eco', 'normal', 'turbo'].includes(merged.mode)) merged.mode = 'normal'
    if (!['auto', 'manual', 'max'].includes(merged.fanMode)) merged.fanMode = 'auto'
    return merged
  } catch {
    return base
  }
}

function persistSimConfig(config: SimConfig) {
  try {
    localStorage.setItem(SIM_CONFIG_STORAGE_KEY, JSON.stringify(config))
  } catch {
    // Storage may be unavailable (private mode); simulation still runs.
  }
}

/**
 * Persist the live simulation state so a page refresh does not reset the rig.
 * Stores config + state together with an absolute timestamp so the physics can
 * resume from where it left off (dt is computed against wall-clock time).
 */
function persistSimState(config: SimConfig, state: SimState) {
  try {
    const payload = {
      ...state,
      savedAt: Date.now(),
      config,
    }
    localStorage.setItem(SIM_STATE_STORAGE_KEY, JSON.stringify(payload))
  } catch {
    // Storage unavailable (private mode, etc.) - simulation still runs.
  }
}

/**
 * Load previously persisted sim state, if any. `last` is rebased onto
 * `performance.now()` so the next tick computes the correct elapsed dt from
 * the moment the page was closed.
 */
function loadSimState(): { config: SimConfig; state: SimState } | null {
  try {
    const raw = localStorage.getItem(SIM_STATE_STORAGE_KEY)
    if (!raw) return null
    const payload = JSON.parse(raw)
    const savedAt = Number(payload.savedAt || Date.now())
    const elapsed = Math.min(Math.max(0, Date.now() - savedAt), 300) // max 5 min catch-up
    const now = performance.now()
    // Rebase `last` so dt = now - last == elapsed wall-clock time.
    payload.last = Math.max(0, now - elapsed)
    return { config: payload.config, state: payload }
  } catch {
    return null
  }
}

function createSimState(config: SimConfig, now: number): SimState {
  const ambient = config.ambient
  return {
    on: false,
    paused: false,
    fault: false,
    pool: 'idle',
    mode: config.mode,
    ambient,
    temp: ambient,
    boards: [ambient, ambient, ambient],
    exhaust: ambient,
    fan: 0,
    hash: 0,
    power: 0,
    energy: 0,
    uptime: 0,
    accepted: 0,
    rejected: 0,
    blocks: 0,
    coin: 0,
    hashHist: [],
    tempHist: [],
    events: [],
    cover: false,
    boardFault: -1,
    last: now,
    simTime: 0,
    shareAccumulator: 0,
    poolTimer: 0,
    historyTimer: 0,
  }
}

function fmtTime(s: number): string {
  s = Math.floor(s)
  return [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60]
    .map((x) => String(x).padStart(2, '0'))
    .join(':')
}

function clamp(v: number, a: number, b: number): number {
  return Math.max(a, Math.min(b, v))
}

function logEvent(state: SimState, msg: string, cls: SimEventClass = 'info') {
  state.events.unshift({
    time: new Date().toLocaleTimeString([], { hour12: false }),
    message: msg,
    cls,
  })
  if (state.events.length > 200) state.events.pop()
}

function simTick(state: SimState, config: SimConfig, dt: number) {
  if (state.paused) return
  state.simTime += dt

  if (state.poolTimer > 0) {
    state.poolTimer -= dt
    if (state.poolTimer <= 0 && state.on) {
      state.poolTimer = 0
      state.pool = 'connected'
      logEvent(state, 'Simulated pool authorization successful. Hashing started.', 'ok')
    }
  }

  const active = state.on && state.pool === 'connected'
  const m = MODES[state.mode]
  const load = state.on ? (active ? 1 : IDLE_LOAD) : 0
  const targetFan =
    config.fanMode === 'max'
      ? 1
      : config.fanMode === 'manual'
        ? config.manualFan / 100
        : state.on
          ? clamp(0.28 + (state.temp - 45) / 42, 0.25, 1)
          : clamp((state.temp - 34) / 35, 0, 0.35)
  state.fan += (targetFan - state.fan) * Math.min(1, dt * 1.8)

  const coverPenalty = state.cover ? 1.13 : 1
  const voltFactor = config.voltage / 110
  const freqFactor = config.frequency / 600
  const powerTarget =
    state.on
      ? config.nominalW *
        m.power *
        (0.35 + 0.65 * load) *
        voltFactor ** 2 *
        freqFactor *
        (config.powerLimit / 100)
      : 0
  const heatInput = load * 46 * m.heat * freqFactor * voltFactor * coverPenalty
  const cooling = (0.30 + state.fan * 0.85) * (state.cover ? 0.72 : 1)
  const base = config.ambient + heatInput * (1.02 - 0.37 * cooling)
  state.temp += (base - state.temp) * Math.min(1, dt * 0.20)

  state.boards = state.boards.map((v, i) => {
    const ripple = active ? Math.sin(state.simTime * (0.7 + i * 0.15)) * 0.6 : 0
    const faultBonus = state.boardFault === i && state.on ? FAULT_TEMP_BONUS_C : 0
    const local = base + BOARD_OFFSETS_C[i] + ripple + faultBonus
    return v + (local - v) * Math.min(1, dt * (0.18 + i * 0.008))
  })
  state.exhaust +=
    (config.ambient +
      Math.max(0, state.temp - config.ambient) * (0.48 + state.fan * 0.22) -
      state.exhaust) *
    Math.min(1, dt * 0.25)

  const derate = clamp(1 - Math.max(0, state.temp - DERATE_THRESHOLD_C) * DERATE_SLOPE, MIN_DERATE, 1)
  const boardHealth = state.boardFault >= 0 ? 0.66 : 1
  const hashTarget = active
    ? config.nominalTH *
        m.hash *
        freqFactor *
        derate *
        (0.92 + 0.08 * voltFactor) *
        boardHealth *
        Math.sqrt(config.powerLimit / 100)
    : 0
  state.hash += (hashTarget - state.hash) * Math.min(1, dt * 2.1)
  state.power += (powerTarget - state.power) * Math.min(1, dt * 1.7)
  state.energy += (state.power * dt) / 3_600_000

  if (active) {
    state.uptime += dt
    const shareRate = state.hash * SHARE_RATE_PER_TH
    state.shareAccumulator += shareRate * dt
    while (state.shareAccumulator >= 1) {
      state.shareAccumulator -= 1
      if (Math.random() < ACCEPT_PROBABILITY) {
        state.accepted++
        if (state.accepted % 25 === 0) {
          logEvent(state, `Accepted simulated share · total ${state.accepted}`, 'ok')
        }
      } else {
        state.rejected++
        logEvent(state, 'Simulated share rejected: stale response', 'warn')
      }
    }
    if (Math.random() < dt * state.hash * BLOCK_PROB_PER_TH_PER_S) {
      state.blocks++
      logEvent(
        state,
        'Simulated block event generated. No real block or reward exists.',
        'warn'
      )
    }
    // Direct coin mining: rigs mine coins, no external pool middleman.
    // coin_per_second = (hash / difficulty) * blockReward / blockTime
    if (config.difficulty > 0 && config.blockTime > 0 && state.hash > 0) {
      state.coin +=
        (state.hash / config.difficulty) *
        (config.blockReward / config.blockTime) *
        dt
    }
  }

  // Thermal shutdown.
  if (
    state.on &&
    (state.temp >= config.tempLimit ||
      state.boards.some((t) => t >= config.tempLimit + 4))
  ) {
    state.on = false
    state.fault = true
    state.pool = 'fault'
    state.poolTimer = 0
    logEvent(
      state,
      `Thermal protection shutdown. Peak board temperature ${Math.max(...state.boards).toFixed(1)} °C.`,
      'bad'
    )
  }

  // Chart history: one sample per simulated second, 120-point rolling window.
  state.historyTimer += dt
  if (state.historyTimer >= 1) {
    state.historyTimer = 0
    state.hashHist.push(state.hash)
    state.tempHist.push(state.temp)
    if (state.hashHist.length > 120) state.hashHist.shift()
    if (state.tempHist.length > 120) state.tempHist.shift()
  }
}

// ---------------------------------------------------------------------------
// Canvas sparkline charts
// ---------------------------------------------------------------------------

function Sparkline({
  data,
  color,
  height = 100,
  max,
}: {
  data: number[]
  color: string
  height?: number
  max?: number
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const c = canvasRef.current
    if (!c) return
    const ctx = c.getContext('2d')
    if (!ctx) return
    const dpr = Math.min(window.devicePixelRatio || 1, 2)
    const rect = c.getBoundingClientRect()
    const w = rect.width
    const h = rect.height || height
    c.width = Math.round(w * dpr)
    c.height = Math.round(h * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, w, h)

    if (data.length < 2) return

    const dataMax = max ?? Math.max(...data)

    // Grid lines.
    ctx.strokeStyle = '#293744'
    ctx.lineWidth = 1
    for (let n = 1; n <= 3; n++) {
      ctx.beginPath()
      ctx.moveTo(0, (n * h) / 4)
      ctx.lineTo(w, (n * h) / 4)
      ctx.stroke()
    }

    // Line.
    ctx.beginPath()
    data.forEach((v, i) => {
      const x = (i / Math.max(1, data.length - 1)) * w
      const y = h - 6 - clamp01(v / dataMax) * (h - 13)
      if (i === 0) ctx.moveTo(x, y)
      else ctx.lineTo(x, y)
    })
    ctx.strokeStyle = color
    ctx.lineWidth = 2
    ctx.stroke()
  }, [data, color, height, max])

  return (
    <canvas
      ref={canvasRef}
      style={{ width: '100%', height, display: 'block', background: '#0d141b', border: '1px solid #202d38', borderRadius: 7 }}
    />
  )
}

function clamp01(v: number): number {
  return clamp(v, 0, 1)
}

// ---------------------------------------------------------------------------
// Real mode types
// ---------------------------------------------------------------------------

interface RealMinerDetail {
  id: string
  name: string
  sku_name: string
  sku_hardware_class?: string
  sku_reference_hardware?: string
  sku_image_url?: string
  sku_specs?: Record<string, unknown>
  status: string
  algorithm: string
  reward_asset: string
  base_hashrate_ths: string
  bonus_hashrate_ths: string
  effective_hashrate_ths: string
  base_power_w: string
  bonus_power_w: string
  effective_power_w: string
  effective_efficiency_jth: string
  uptime_pct: string
  days_remaining?: number
  expires_at: string | null
  provisioned_at: string | null
  started_at: string | null
  is_sandbox?: boolean
  latest_telemetry?: TelemetrySample | null
}

interface TelemetrySample {
  recorded_at: string
  hashrate_ths: string
  accepted_shares: number
  rejected_shares: number
  stale_shares?: number
  temp_board_c: number | null
  temp_chip_c?: number | null
  power_actual_w: string
  fan_rpm: number | null
  uptime_seconds?: number
  is_mining: boolean
  source: string
  raw_payload: Record<string, unknown>
}

interface MinerTelemetryResponse {
  miner_id: string
  miner_name: string
  count: number
  results: TelemetrySample[]
  latest: TelemetrySample | null
}

export function MinerDetailPage() {
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  return sandboxActive ? <SandboxMinerDetailPage /> : <RealMinerDetailPage />
}

function RealMinerDetailPage() {
  const { minerUuid } = useParams()
  const navigate = useNavigate()
  const validParam = isUuid(minerUuid)
  const minerQuery = useQuery({
    queryKey: ['real-miner', minerUuid],
    queryFn: () =>
      api.get<RealMinerDetail>(`/miners/${encodeURIComponent(minerUuid ?? '')}/`),
    enabled: validParam,
  })
  // Poll rig telemetry at the simulator's tick cadence so the charts and
  // latest readings track the actual allocated rig, not a snapshot taken
  // when the page first loaded.
  const telemetryQuery = useQuery({
    queryKey: ['miner-telemetry', minerUuid],
    queryFn: () =>
      api.get<MinerTelemetryResponse>(
        `/miners/${encodeURIComponent(minerUuid ?? '')}/telemetry/?limit=60`
      ),
    enabled: validParam,
    refetchInterval: 30_000,
  })
  const miner = minerQuery.data
  const telemetrySamples = telemetryQuery.data?.results ?? []
  const latestTelemetry = telemetryQuery.data?.latest ?? miner?.latest_telemetry ?? null
  const hashSeries = telemetrySamples.map((s) => Number(s.hashrate_ths) || 0)
  const tempSeries = telemetrySamples.flatMap((s) =>
    s.temp_board_c != null && Number.isFinite(s.temp_board_c) ? [s.temp_board_c] : []
  )
  const acceptedInWindow = telemetrySamples.reduce((sum, s) => sum + (s.accepted_shares || 0), 0)
  const rejectedInWindow = telemetrySamples.reduce((sum, s) => sum + (s.rejected_shares || 0), 0)

  if (minerQuery.isLoading)
    return <Card><p className="text-sm text-text-secondary">Loading miner…</p></Card>
  if (!miner || minerQuery.error)
    return (
      <div className="space-y-4">
        <SectionHeading title="Miner not found" />
        <Alert tone="warning">{String(minerQuery.error ?? 'That miner is not available.')}</Alert>
        <Button variant="secondary" onClick={() => navigate('/miners')} icon={<IconArrowLeft />}>
          Back to my miners
        </Button>
      </div>
    )

  const profile = hardwareProfile(miner.sku_hardware_class)

  return (
    <div className="space-y-6">
      <Link to="/miners" className="btn btn-ghost !px-0 text-text-secondary">
        <IconArrowLeft className="text-lg" /> My miners
      </Link>
      <SectionHeading title={miner.name || miner.sku_name}>
        <div className="flex flex-wrap gap-2">
          <Badge tone={miner.status === 'active' ? 'success' : 'neutral'}>
            {miner.status}
          </Badge>
          <Badge tone="info">{profile.label}</Badge>
          <Badge tone="neutral">{miner.algorithm}</Badge>
        </div>
      </SectionHeading>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card>
          <p className="text-xs uppercase text-text-muted">Effective hashrate</p>
          <p className="mt-2 text-2xl font-semibold">{formatHashrate(miner.effective_hashrate_ths)}</p>
          <p className="mt-1 text-xs text-text-secondary">
            {formatHashrate(miner.base_hashrate_ths)} base + {formatHashrate(miner.bonus_hashrate_ths)} upgrades
          </p>
        </Card>
        <Card>
          <p className="text-xs uppercase text-text-muted">Power draw</p>
          <p className="mt-2 text-2xl font-semibold">{formatPower(miner.effective_power_w)}</p>
          <p className="mt-1 text-xs text-text-secondary">Metered each epoch</p>
        </Card>
        <Card>
          <p className="text-xs uppercase text-text-muted">Efficiency</p>
          <p className="mt-2 text-2xl font-semibold">{Number(miner.effective_efficiency_jth).toFixed(1)} J/TH</p>
        </Card>
        <Card>
          <p className="text-xs uppercase text-text-muted">Uptime</p>
          <p className="mt-2 text-2xl font-semibold">{formatPercent(miner.uptime_pct, 1)}</p>
        </Card>
      </div>

      {latestTelemetry?.source === 'simulator' ? (
        <Alert tone="warning" title="Simulated rig readings">
          These readings are generated by the fleet simulator, not a physical collector. They are for operational
          preview only and are not evidence of mined output or customer earnings.
        </Alert>
      ) : null}

      {telemetrySamples.length > 0 ? (
        <Card>
          <CardHeader
            title="Rig telemetry"
            subtitle={
              latestTelemetry
                ? `Latest sample ${timeAgo(latestTelemetry.recorded_at)} · source ${latestTelemetry.source}${
                    telemetryQuery.isFetching ? ' · refreshing…' : ''
                  }`
                : undefined
            }
            action={
              latestTelemetry ? (
                <Badge tone={latestTelemetry.source === 'simulator' ? 'warning' : latestTelemetry.is_mining ? 'success' : 'neutral'}>
                  {latestTelemetry.source === 'simulator'
                    ? 'Simulated readings'
                    : latestTelemetry.is_mining ? 'Mining now' : 'Not hashing'}
                </Badge>
              ) : null
            }
          />
          <div className="grid gap-4 lg:grid-cols-2">
            <div>
              <div className="mb-2 flex justify-between text-[10px] text-text-secondary">
                <span>HASHRATE HISTORY</span>
                <span>{formatHashrate(latestTelemetry?.hashrate_ths ?? '0')}</span>
              </div>
              <Sparkline
                data={hashSeries}
                color="#f3a83b"
                max={Math.max(Number(miner.effective_hashrate_ths) * 1.5, ...hashSeries, 1)}
              />
            </div>
            <div>
              <div className="mb-2 flex justify-between text-[10px] text-text-secondary">
                <span>BOARD TEMPERATURE HISTORY</span>
                <span>{latestTelemetry?.temp_board_c != null ? `${latestTelemetry.temp_board_c.toFixed(1)} °C` : '—'}</span>
              </div>
              <Sparkline data={tempSeries} color="#63b7f2" max={110} />
            </div>
          </div>
          <dl className="mt-4 grid gap-4 border-t border-border-subtle pt-3 sm:grid-cols-4">
            <KeyValue label="Accepted shares (shown window)">{acceptedInWindow.toLocaleString()}</KeyValue>
            <KeyValue label="Rejected shares (shown window)">{rejectedInWindow.toLocaleString()}</KeyValue>
            <KeyValue label="Fan">{latestTelemetry?.fan_rpm ?? '—'} RPM</KeyValue>
            <KeyValue label="Power">{latestTelemetry ? formatPower(latestTelemetry.power_actual_w) : '—'}</KeyValue>
          </dl>
        </Card>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Contract and hardware" subtitle={miner.sku_name} icon={<IconChip />} />
          <div className="flex flex-col gap-4 sm:flex-row">
            <img
              src={hardwareImage(miner.sku_hardware_class, miner.sku_image_url)}
              alt={`${miner.sku_name} hardware`}
              className="h-28 w-full rounded-lg border border-border-subtle bg-surface-2 object-cover sm:w-44"
              loading="lazy"
            />
            <dl className="min-w-0 flex-1">
              <KeyValue label="Hardware class">{profile.label}</KeyValue>
              {miner.sku_reference_hardware ? <KeyValue label="Modelled on">{miner.sku_reference_hardware}</KeyValue> : null}
              <KeyValue label="Reward asset">{miner.reward_asset}</KeyValue>
              <KeyValue label="Provisioned">{miner.provisioned_at ? new Date(miner.provisioned_at).toLocaleString() : 'Not provisioned'}</KeyValue>
              <KeyValue label="Started">{miner.started_at ? new Date(miner.started_at).toLocaleString() : 'Not started'}</KeyValue>
              <KeyValue label="Expires">{miner.expires_at ? new Date(miner.expires_at).toLocaleString() : 'No expiry'}</KeyValue>
              <KeyValue label="Days remaining">{miner.days_remaining ?? 0}</KeyValue>
            </dl>
          </div>
          {latestTelemetry ? (
            <div className="mt-4 border-t border-border-subtle pt-4">
              <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Live telemetry</p>
              <dl className="mt-3 grid gap-4 sm:grid-cols-4">
                <KeyValue label="Hashrate">{formatHashrate(latestTelemetry.hashrate_ths)}</KeyValue>
                <KeyValue label="Power">{formatPower(latestTelemetry.power_actual_w)}</KeyValue>
                <KeyValue label="Board temp">{latestTelemetry.temp_board_c ?? '—'} °C</KeyValue>
                <KeyValue label="Fan">{latestTelemetry.fan_rpm ?? '—'} RPM</KeyValue>
              </dl>
              <p className="mt-2 text-xs text-text-secondary">
                Source: {latestTelemetry.source} · {timeAgo(latestTelemetry.recorded_at)}
              </p>
            </div>
          ) : (
            <div className="mt-4">
              <Alert tone="neutral">
                No rig telemetry has been recorded for this miner yet. Live readings appear here once the
                allocated rig starts reporting.
              </Alert>
            </div>
          )}
        </Card>
        <Card>
          <CardHeader title="Earnings" />
          <p className="text-sm text-text-secondary">Realised rewards are published per epoch and per customer only on authenticated earnings; no mock lifetime payout is shown.</p>
          <Button className="mt-4 w-full" onClick={() => navigate('/earnings')}>
            Open earnings
          </Button>
        </Card>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Sandbox mode - full X9 simulator UI
// ---------------------------------------------------------------------------

function SandboxMinerDetailPage() {
  const { minerUuid } = useParams()
  const navigate = useNavigate()
  const miner = SANDBOX_MINERS.find((entry) => entry.id === minerUuid)

  if (!miner) {
    return (
      <div className="space-y-4">
        <SectionHeading title="Miner not found" />
        <Alert tone="warning">That miner is not part of this session.</Alert>
        <Button variant="secondary" onClick={() => navigate('/miners')} icon={<IconArrowLeft />}>
          Back to my miners
        </Button>
      </div>
    )
  }

  return <SandboxMinerSimulatorPage miner={miner} />
}

function SandboxMinerSimulatorPage({ miner }: { miner: (typeof SANDBOX_MINERS)[number] }) {
  const hardwareClass = classifyAlgorithm(miner.algorithm)
  const profile = hardwareProfile(hardwareClass)

  // Simulation state, owned by this component instance. The config ref is
  // what the physics loop reads; cfgUi mirrors it for controlled inputs.
  const simRef = useRef<SimState | null>(null)
  const configRef = useRef<SimConfig | null>(null)
  const frameRef = useRef<number>(0)

  const [uiMode, setUiMode] = useState<'beginner' | 'advanced'>('beginner')
  const [view, setView] = useState<'front' | 'rear' | 'left' | 'top' | 'iso'>('iso')
  const [advancedEnabled, setAdvancedEnabled] = useState(false)
  const [selectedComponent, setSelectedComponent] = useState('chassis')
  const [lightTheme, setLightTheme] = useState(false)
  const [, setUiTick] = useState(0)

  // Lazy-init during render so the first paint already has live state
  // (initialising in useEffect crashes the first render on a null ref).
  // Restore from localStorage if a previous session exists, so the miner
  // stays on/off across refreshes and the physics resumes from where it
  // left off.
  if (configRef.current === null) {
    const restored = loadSimState()
    if (restored) {
      configRef.current = restored.config
      simRef.current = restored.state
      logEvent(
        simRef.current,
        `Session restored. Rig ${simRef.current.on ? 'running' : 'offline'}.`
      )
    } else {
      configRef.current = loadSimConfig(
        Number.parseFloat(miner.effective_hashrate_ths),
        Number.parseFloat(miner.effective_power_w)
      )
      simRef.current = createSimState(configRef.current, performance.now())
      logEvent(simRef.current, 'Professional simulator initialized. All mining activity is simulated.')
    }
  }
  const [cfgUi, setCfgUi] = useState<SimConfig>(() => configRef.current!)

  const updateConfig = useCallback((patch: Partial<SimConfig>) => {
    const ref = configRef.current!
    Object.assign(ref, patch)
    const next = { ...ref }
    persistSimConfig(next)
    setCfgUi(next)
    if (patch.mode) simRef.current!.mode = patch.mode
    if (patch.ambient != null) simRef.current!.ambient = patch.ambient
  }, [])

  // Main simulation loop (requestAnimationFrame, like X9). Physics runs every
  // frame; React re-renders at ~5 Hz so numbers and charts stay live without
  // re-rendering the whole page 60 times a second. State is persisted every
  // 5 seconds and on unload so a refresh never resets the rig.
  useEffect(() => {
    const state = simRef.current!
    const config = configRef.current!
    let lastUI = 0
    let lastSave = 0

    const loop = (now: number) => {
      frameRef.current = requestAnimationFrame(loop)
      const dt = Math.min(0.05, (now - state.last) / 1000)
      state.last = now
      simTick(state, config, dt)
      if (now - lastSave > 5000) {
        lastSave = now
        persistSimState(config, state)
      }
      if (now - lastUI > 180) {
        lastUI = now
        setUiTick((t) => t + 1)
      }
    }
    frameRef.current = requestAnimationFrame(loop)
    return () => {
      cancelAnimationFrame(frameRef.current)
      persistSimState(config, state)
    }
  }, [])

  // Derived readings for display.
  const state = simRef.current!
  const config = cfgUi
  const eff = state.hash > 0.05 ? state.power / state.hash : 0
  const avg = (arr: number[]) =>
    arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : 0
  const maxHash = config.nominalTH * 1.5
  const maxTemp = 110
  const coinDisplay = state.coin > 0 ? state.coin.toFixed(8) : '0.00000000'

  // Control handlers.
  const bump = useCallback(() => setUiTick((t) => t + 1), [])

  const togglePower = useCallback(() => {
    const cfg = configRef.current!
    if (state.paused) {
      logEvent(state, 'Resume the simulation before powering the miner.', 'warn')
      bump()
      return
    }
    if (state.on) {
      state.on = false
      state.poolTimer = 0
      state.pool = 'idle'
      logEvent(state, 'Miner stopped by operator', 'warn')
      bump()
      return
    }
    if (state.temp >= cfg.tempLimit - 5) {
      logEvent(state, 'Start blocked: temperature must cool below the restart threshold.', 'bad')
      bump()
      return
    }
    state.on = true
    state.fault = false
    state.pool = 'connecting'
    state.poolTimer = 3
    logEvent(state, 'Power sequence initiated. Initializing simulated control board.')
    logEvent(state, 'Connecting to local simulated pool endpoint.')
    bump()
  }, [state, bump])

  const togglePause = useCallback(() => {
    state.paused = !state.paused
    logEvent(state, state.paused ? 'Simulation paused.' : 'Simulation resumed.')
    bump()
  }, [state, bump])

  const setMode = useCallback(
    (mode: 'eco' | 'normal' | 'turbo') => {
      updateConfig({ mode })
      logEvent(state, `Mining profile set to ${mode.toUpperCase()}`)
      bump()
    },
    [state, updateConfig, bump]
  )

  const setFanMode = useCallback(
    (mode: 'auto' | 'manual' | 'max') => {
      updateConfig({ fanMode: mode })
      logEvent(state, `Fan control changed to ${mode}`)
      bump()
    },
    [state, updateConfig, bump]
  )

  const toggleCover = useCallback(() => {
    state.cover = !state.cover
    logEvent(
      state,
      state.cover ? 'Service cover opened. Thermal efficiency reduced.' : 'Service cover secured.'
    )
    bump()
  }, [state, bump])

  const injectFault = useCallback(
    (board: number) => {
      state.boardFault = board
      logEvent(
        state,
        board < 0 ? 'Injected board fault cleared.' : `Simulated fault injected into hashboard ${board + 1}.`,
        board < 0 ? 'ok' : 'warn'
      )
      bump()
    },
    [state, bump]
  )

  const clearFault = useCallback(() => {
    const cfg = configRef.current!
    if (state.fault && state.temp >= cfg.tempLimit - 10) {
      logEvent(state, 'Fault cannot be cleared: allow the unit to cool further.', 'bad')
      bump()
      return
    }
    state.fault = false
    state.boardFault = -1
    state.pool = state.pool === 'fault' ? 'idle' : state.pool
    logEvent(state, 'Fault acknowledgement recorded and injected board fault cleared.', 'ok')
    bump()
  }, [state, bump])

  const runSelfTest = useCallback(() => {
    const cfg = configRef.current!
    logEvent(state, 'Diagnostic sequence started. Checking simulated controller, hashboards, fans and thermal sensors.')
    bump()
    window.setTimeout(() => {
      const fail = state.temp > cfg.tempLimit - 8
      logEvent(
        state,
        fail
          ? 'Self-test complete: Thermal headroom low'
          : 'Self-test complete: All simulated subsystems passed diagnostic checks',
        fail ? 'warn' : 'ok'
      )
      bump()
    }, 900)
  }, [state, bump])

  const inspectComponent = useCallback(
    (label: string) => {
      setSelectedComponent(label)
      logEvent(state, `Component inspection selected: ${label}`)
      bump()
    },
    [state, bump]
  )

  const exportReport = useCallback(() => {
    const report = {
      generatedAt: new Date().toISOString(),
      notice: 'All values are locally simulated; no real mining or pool connection.',
      profile: config.mode,
      hardwareProfile: {
        nominalHashrateTHs: config.nominalTH,
        nominalPowerW: config.nominalW,
        verifiedManufacturerSpecification: false,
      },
      configuration: config,
      performance: {
        hashrateTHs: state.hash,
        powerW: state.power,
        efficiencyWPerTH: eff,
        energyKWh: state.energy,
        estimatedElectricityCost: state.energy * config.costPerKwh,
        temperatureC: state.temp,
        boardTemperaturesC: state.boards,
        fanFraction: state.fan,
        uptimeSeconds: state.uptime,
        acceptedShares: state.accepted,
        rejectedShares: state.rejected,
        simulatedBlockEvents: state.blocks,
        coinMined: state.coin,
      },
      events: state.events,
    }
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `cryptomine-sim-${miner.id}.json`
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    logEvent(state, 'Simulation report exported.')
    bump()
  }, [state, config, eff, miner.id, bump])


  return (
    <div className={`space-y-6 ${lightTheme ? 'sim-light' : ''}`}>
      <SandboxBanner />
      <Link to="/miners" className="btn btn-ghost !px-0 text-text-secondary">
        <IconArrowLeft className="text-lg" /> My miners
      </Link>

      <SectionHeading title={miner.name || miner.sku.name}>
        <div className="flex flex-wrap gap-2">
          <Badge tone={state.on ? 'success' : 'neutral'}>{state.fault ? 'FAULT' : state.on ? 'RUNNING' : 'OFFLINE'}</Badge>
          <Badge tone="info">{profile.label}</Badge>
          <Badge tone="warning">Simulated</Badge>
          <Badge tone="neutral">{miner.algorithm}</Badge>
          <Button variant="ghost" onClick={() => setLightTheme((v) => !v)}>
            {lightTheme ? 'Dark UI' : 'Light UI'}
          </Button>
          <Button variant="ghost" onClick={exportReport} icon={<IconExport />}>
            Export report
          </Button>
        </div>
      </SectionHeading>

      <div className="layout grid gap-6 md:grid-cols-12">
        {/* LEFT COLUMN: stage + metrics + charts (span 8) */}
        <div className="md:col-span-8 space-y-6">
          {/* 3D hardware inspection stage */}
          <Card className="h-[510px] flex flex-col">
            <div className="card-head flex items-center justify-between gap-12 px-4 py-3 border-b border-border-subtle bg-surface-2/40 shrink-0">
              <div>
                <h2 className="font-semibold uppercase tracking-wider text-xs text-text-primary">3D Hardware inspection</h2>
                <p className="text-[10px] text-text-muted font-mono">INTERACTIVE MODEL · LIVE STATE</p>
              </div>
              <div className="flex gap-2">
                <span className="text-[10px] text-text-muted">UNIT <b className="text-text-primary">SIM-{miner.id.slice(-4).toUpperCase()}</b></span>
                <span className={`text-[10px] px-2 py-0.5 rounded border ${state.fault ? 'border-warn-500/30 text-warn-400' : state.on ? 'border-accent-500/30 text-accent-400' : 'border-border-subtle text-text-muted'}`}>
                  {state.fault ? 'FAULT' : state.on ? 'RUNNING' : 'POWER OFF'}
                </span>
              </div>
            </div>
            <div className="flex-1 relative overflow-hidden bg-gradient-to-b from-[#1a242d] to-[#0c1218]">
              {/* Fallback canvas model (no Three.js dependency) */}
              <FallbackCanvasModel view={view} state={state} onInspect={inspectComponent} />
              <div className="absolute top-4 left-4 right-4 flex justify-between pointer-events-none gap-3">
                <span className="bg-[#091017b8] border border-[#65758455] px-3 py-1.5 rounded text-[11px] font-mono text-text-secondary backdrop-blur">
                  UNIT <b className="text-accent-400">SIM-{miner.id.slice(-4).toUpperCase()}</b>
                </span>
                <span className="bg-[#091017b8] border border-[#65758455] px-3 py-1.5 rounded text-[11px] font-mono text-text-secondary backdrop-blur">
                  STATUS <b className={state.fault ? 'text-warn-400' : state.on ? 'text-accent-400' : 'text-text-muted'}>{state.fault ? 'FAULT' : state.on ? 'RUNNING' : 'POWER OFF'}</b>
                </span>
              </div>
              <div className="absolute bottom-4 left-4 right-4 flex justify-between items-end gap-2 pointer-events-none">
                <span className="text-[10px] text-text-secondary text-shadow">Drag to orbit · Select components to inspect</span>
                <div className="flex gap-1">
                  {STAGE_VIEWS.map((v) => (
                    <button
                      key={v}
                      onClick={() => setView(v)}
                      className="bg-[#0b121acc] border border-[#62717d] text-[#dce5eb] px-2 py-1 text-[10px] rounded hover:border-amber-400"
                    >
                      {v.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>
            </div>
            <div className="border-t border-border-subtle p-3 bg-surface-2/40">
              <div className="flex flex-wrap items-center gap-3">
                <Button variant={state.on ? 'primary' : 'secondary'} onClick={togglePower}>
                  {state.on ? 'Power off' : 'Power on'}
                </Button>
                <Button variant="ghost" onClick={togglePause}>
                  {state.paused ? 'Resume simulation' : 'Pause simulation'}
                </Button>
                <Button variant="ghost" onClick={toggleCover}>
                  {state.cover ? 'Close service cover' : 'Open service cover'}
                </Button>
                <Button variant="ghost" onClick={() => setView('iso')}>
                  Reset camera
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => {
                    logEvent(state, 'Inspection mode: click a visible component in the 3D model.')
                    bump()
                  }}
                >
                  Component inspection
                </Button>
                <span className="ml-auto text-[10px] text-text-muted">Selected: {selectedComponent}</span>
              </div>
            </div>
          </Card>

          {/* Live performance metrics */}
          <Card>
            <div className="card-head flex items-center justify-between gap-12 px-4 py-3 border-b border-border-subtle bg-surface-2/40 shrink-0">
              <div>
                <h2 className="font-semibold uppercase tracking-wider text-xs text-text-primary">Live performance</h2>
                <p className="text-[10px] text-text-muted font-mono">UPDATED {new Date().toLocaleTimeString()}</p>
              </div>
            </div>
            <div className="grid gap-3 p-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard label="Current hashrate" unit="TH/s" value={state.hash.toFixed(2)} trend={state.on ? (state.pool === 'connected' ? '● Hashing active' : '● Initializing') : '● Idle'} trendColor={state.on ? 'text-accent-400' : 'text-text-muted'} />
              <MetricCard label="Power draw" unit="Watts" value={Math.round(state.power).toLocaleString()} trend={state.on ? 'Operating load' : 'No load'} trendColor="text-text-secondary" />
              <MetricCard label="Efficiency" unit="W/TH" value={eff ? eff.toFixed(0) : '—'} trend="Lower is better" trendColor="text-text-secondary" />
              <MetricCard label="Coins mined" unit="BTC" value={coinDisplay} trend="Direct from rig, no pool" trendColor="text-accent-400" />
              <MetricCard label="Energy consumed" unit="kWh" value={state.energy.toFixed(3)} trend="Session total" trendColor="text-text-secondary" />
              <MetricCard label="Accepted shares" unit="Shares" value={state.accepted.toLocaleString()} trend={`${state.rejected} rejected`} trendColor="text-text-secondary" />
              <MetricCard label="Uptime" unit="Mining time" value={fmtTime(state.uptime)} trend={state.pool === 'connected' ? 'Pool authorized' : state.pool === 'connecting' ? 'Connecting…' : state.pool === 'fault' ? 'Fault shutdown' : 'Pool disconnected'} trendColor={state.pool === 'connected' ? 'text-accent-400' : state.pool === 'fault' ? 'text-warn-400' : 'text-text-muted'} />
              <MetricCard label="Board temperature" unit="°C · average" value={state.temp.toFixed(1)} trend={state.fault ? 'Thermal fault' : state.temp > 80 ? 'Thermal throttling' : state.temp > 70 ? 'Running warm' : 'Thermal normal'} trendColor={state.fault ? 'text-warn-400' : state.temp > 80 ? 'text-warn-400' : state.temp > 70 ? 'text-warn-400' : 'text-accent-400'} />
              <MetricCard label="Cooling fan" unit="RPM" value={Math.round(state.fan * FAN_MAX_RPM).toLocaleString()} trend={state.fan > 0.05 ? 'Cooling active' : 'Fan stopped'} trendColor={state.fan > 0.05 ? 'text-accent-400' : 'text-text-muted'} />
            </div>
          </Card>

          {/* Two charts */}
          <Card>
            <div className="p-4 grid gap-3 lg:grid-cols-2">
              <div>
                <div className="flex justify-between text-[10px] text-text-secondary mb-2">
                  <span>HASHRATE HISTORY</span>
                  <span>AVG {avg(state.hashHist).toFixed(2)} TH/s</span>
                </div>
                <Sparkline data={state.hashHist} color="#f3a83b" max={maxHash} />
              </div>
              <div>
                <div className="flex justify-between text-[10px] text-text-secondary mb-2">
                  <span>THERMAL HISTORY</span>
                  <span>AVG {avg(state.tempHist).toFixed(1)} °C</span>
                </div>
                <Sparkline data={state.tempHist} color="#63b7f2" max={maxTemp} />
              </div>
            </div>
          </Card>
        </div>

        {/* RIGHT COLUMN: controls + diagnostics + pool (span 4) */}
        <div className="md:col-span-4 space-y-6">
          {/* Operating controls */}
          <Card>
            <CardHeader title="Operating controls" subtitle="CONTROL DECK" />
            <div className="space-y-4">
              <div>
                <p className="text-xs text-text-secondary mb-2">Operating interface</p>
                <div className="flex gap-1">
                  {(['beginner', 'advanced'] as const).map((ui) => (
                    <button
                      key={ui}
                      onClick={() => {
                        setUiMode(ui)
                        logEvent(state, `Interface changed to ${ui} mode`)
                        bump()
                      }}
                      className={`flex-1 py-2 text-xs rounded border ${uiMode === ui ? 'bg-[#563d1e] border-amber-400 text-[#ffd18b]' : 'bg-surface-2 border-border-subtle text-text-secondary hover:border-border-strong'}`}
                    >
                      {ui === 'beginner' ? 'Beginner' : 'Advanced'}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <p className="text-xs text-text-secondary mb-2">Mining profile</p>
                <div className="flex gap-1">
                  {MINING_MODES.map((m) => (
                    <button
                      key={m}
                      onClick={() => setMode(m)}
                      className={`flex-1 py-2 text-xs rounded border ${config.mode === m ? 'bg-[#563d1e] border-amber-400 text-[#ffd18b]' : 'bg-surface-2 border-border-subtle text-text-secondary hover:border-border-strong'}`}
                    >
                      {m.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <div className="flex justify-between text-xs mb-1">
                  <label className="text-text-secondary">Ambient temperature</label>
                  <span className="text-text-primary font-mono">{config.ambient} °C</span>
                </div>
                <input
                  type="range"
                  min={5}
                  max={45}
                  value={config.ambient}
                  onChange={(e) => {
                    const ambient = Number(e.target.value)
                    updateConfig({ ambient })
                    logEvent(state, `Ambient temperature set to ${ambient} °C`)
                  }}
                  className="w-full h-1 bg-surface-3 rounded appearance-none cursor-pointer accent-amber-500"
                />
                <p className="text-[10px] text-text-muted mt-1">Air temperature entering the miner's cooling path.</p>
              </div>
              <div>
                <div className="flex justify-between text-xs mb-1">
                  <label className="text-text-secondary">Fan control</label>
                  <span className="text-text-primary font-mono">{config.fanMode === 'auto' ? 'Automatic' : config.fanMode === 'max' ? 'Maximum' : 'Manual'}</span>
                </div>
                <select
                  value={config.fanMode}
                  onChange={(e) => setFanMode(e.target.value as 'auto' | 'manual' | 'max')}
                  className="w-full bg-[#0c131a] border border-border-subtle text-text-primary rounded px-3 py-2 text-xs focus:outline-none focus:ring-1 focus:ring-amber-400"
                >
                  <option value="auto">Automatic fan curve</option>
                  <option value="manual">Manual fan speed</option>
                  <option value="max">Maximum cooling</option>
                </select>
                {config.fanMode === 'manual' && (
                  <div className="mt-3">
                    <div className="flex justify-between text-xs mb-1">
                      <label className="text-text-secondary">Manual fan target</label>
                      <span className="text-text-primary font-mono">{config.manualFan}%</span>
                    </div>
                    <input
                      type="range"
                      min={20}
                      max={100}
                      value={config.manualFan}
                      onChange={(e) => {
                        const manualFan = Number(e.target.value)
                        updateConfig({ manualFan })
                        logEvent(state, `Manual fan target set to ${manualFan}%`)
                      }}
                      className="w-full h-1 bg-surface-3 rounded appearance-none cursor-pointer accent-amber-500"
                    />
                  </div>
                )}
              </div>
              <div>
                <div className="flex justify-between text-xs mb-1">
                  <label className="text-text-secondary">Electricity price (per kWh)</label>
                  <span className="text-text-primary font-mono">{config.costPerKwh}</span>
                </div>
                <input
                  type="number"
                  min={0}
                  step={0.01}
                  value={config.costPerKwh}
                  onChange={(e) => {
                    updateConfig({ costPerKwh: Math.max(0, Number(e.target.value) || 0) })
                  }}
                  className="w-full bg-[#0c131a] border border-border-subtle text-text-primary rounded px-3 py-2 text-xs focus:outline-none focus:ring-1 focus:ring-amber-400"
                />
                <p className="text-[10px] text-text-muted mt-1">Electricity cost is an estimate using the entered price.</p>
              </div>
              {uiMode === 'advanced' ? (
                <p className="text-[10px] text-text-muted">
                  Advanced tuning is available below. Frequency and voltage move hashrate, power and heat together —
                  exactly like the real operating point.
                </p>
              ) : null}
            </div>
          </Card>

          {/* Advanced tuning (X9 parity): hidden in beginner mode, gated by Enable */}
          {uiMode === 'advanced' ? (
            <Card>
              <CardHeader
                title="Advanced tuning"
                action={
                  <label className="flex items-center gap-2 text-xs text-text-secondary">
                    <input
                      type="checkbox"
                      checked={advancedEnabled}
                      onChange={(e) => {
                        setAdvancedEnabled(e.target.checked)
                        logEvent(state, `Advanced tuning ${e.target.checked ? 'enabled' : 'disabled'}`)
                        bump()
                      }}
                      className="accent-amber-500"
                    />
                    Enable
                  </label>
                }
              />
              <div className="space-y-4 px-1 pb-4">
                <div className={`px-3 py-2 rounded border text-xs ${advancedEnabled ? 'border-accent-500/30 bg-surface-2/40 text-text-secondary' : 'border-warn-500/30 bg-warn-500/10 text-warn-400'}`}>
                  {advancedEnabled
                    ? 'Advanced tuning enabled. Change parameters carefully; values are illustrative.'
                    : 'Advanced parameters are disabled. Enable them to tune the simulated ASIC operating point.'}
                </div>
                {(
                  [
                    {
                      label: 'Core frequency',
                      display: `${config.frequency} MHz`,
                      min: 400,
                      max: 850,
                      value: config.frequency,
                      onChange: (v: number) => updateConfig({ frequency: v }),
                    },
                    {
                      label: 'Core voltage',
                      display: `${(config.voltage / 100).toFixed(2)} V`,
                      min: 85,
                      max: 125,
                      value: config.voltage,
                      onChange: (v: number) => updateConfig({ voltage: v }),
                    },
                    {
                      label: 'Power limit',
                      display: `${config.powerLimit}%`,
                      min: 50,
                      max: 120,
                      value: config.powerLimit,
                      onChange: (v: number) => updateConfig({ powerLimit: v }),
                    },
                    {
                      label: 'Thermal shutdown threshold',
                      display: `${config.tempLimit} °C`,
                      min: 75,
                      max: 105,
                      value: config.tempLimit,
                      onChange: (v: number) => updateConfig({ tempLimit: v }),
                    },
                  ] as const
                ).map((ctrl) => (
                  <div key={ctrl.label}>
                    <div className="flex justify-between text-xs mb-1">
                      <label className="text-text-secondary">{ctrl.label}</label>
                      <span className="text-text-primary font-mono">{ctrl.display}</span>
                    </div>
                    <input
                      type="range"
                      min={ctrl.min}
                      max={ctrl.max}
                      value={ctrl.value}
                      disabled={!advancedEnabled}
                      onChange={(e) => ctrl.onChange(Number(e.target.value))}
                      className="w-full h-1 bg-surface-3 rounded appearance-none cursor-pointer accent-amber-500 disabled:cursor-not-allowed disabled:opacity-50"
                    />
                  </div>
                ))}
                <div>
                  <label className="mb-1 block text-xs text-text-secondary">Profile hashrate (TH/s)</label>
                  <input
                    type="number"
                    min={0.1}
                    max={1000}
                    step={0.1}
                    value={config.nominalTH}
                    disabled={!advancedEnabled}
                    onChange={(e) => updateConfig({ nominalTH: clamp(Number(e.target.value) || 3, 0.1, 1000) })}
                    className="w-full bg-[#0c131a] border border-border-subtle text-text-primary rounded px-3 py-2 text-xs focus:outline-none focus:ring-1 focus:ring-amber-400 disabled:opacity-50"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-text-secondary">Profile rated power (W)</label>
                  <input
                    type="number"
                    min={100}
                    max={100000}
                    step={10}
                    value={config.nominalW}
                    disabled={!advancedEnabled}
                    onChange={(e) => updateConfig({ nominalW: clamp(Number(e.target.value) || 3100, 100, 100000) })}
                    className="w-full bg-[#0c131a] border border-border-subtle text-text-primary rounded px-3 py-2 text-xs focus:outline-none focus:ring-1 focus:ring-amber-400 disabled:opacity-50"
                  />
                </div>
                <p className="text-[10px] text-text-muted">
                  Profile ratings are editable simulation assumptions, not verified manufacturer specifications.
                  Frequency and voltage are not validated tuning recommendations for any real device.
                </p>
              </div>
            </Card>
          ) : null}

          {/* Thermal & board diagnostics */}
          <Card>
            <CardHeader title="Thermal & board diagnostics" subtitle="SIMULATED SENSORS" />
            <div className="space-y-3">
              <div className={`px-3 py-2 rounded border text-xs ${state.fault ? 'border-warn-500/30 bg-warn-500/10 text-warn-400' : state.temp > 80 ? 'border-warn-500/30 bg-warn-500/10 text-warn-400' : 'border-border-subtle bg-surface-2/40 text-text-secondary'}`}>
                {state.fault ? 'Thermal protection has shut down the miner. Allow cooling before restart.' : state.temp > 80 ? 'Warning: thermal throttling is active.' : 'System ready. No active faults.'}
              </div>
              <div className="grid gap-2 grid-cols-2">
                {[0, 1, 2, 3].map((i) => {
                  const label = i === 3 ? 'Exhaust air' : `Hashboard 0${i + 1}`
                  const temp = i === 3 ? state.exhaust : state.boards[i]
                  const barColor = temp > 85 ? 'bg-warn-500' : temp > 72 ? 'bg-amber-500' : 'bg-accent-500'
                  return (
                    <Card key={i} className="p-3 border-border-subtle bg-surface-2/40">
                      <p className="text-[10px] text-text-secondary">{label}</p>
                      <p className="text-sm font-mono text-text-primary">{temp.toFixed(1)} °C</p>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-3 mt-2">
                        <div className={`h-full rounded-full ${barColor}`} style={{ width: `${clamp((temp - 15) / 90 * 100, 0, 100)}%` }} />
                      </div>
                    </Card>
                  )
                })}
              </div>
              <div>
                <label className="mb-1 block text-xs text-text-secondary">
                  Fault injection (simulation only)
                </label>
                <select
                  value={String(state.boardFault)}
                  onChange={(e) => injectFault(Number(e.target.value))}
                  className="w-full bg-[#0c131a] border border-border-subtle text-text-primary rounded px-3 py-2 text-xs focus:outline-none focus:ring-1 focus:ring-amber-400"
                >
                  <option value="-1">No injected fault</option>
                  <option value="0">Hashboard 01 — thermal / performance fault</option>
                  <option value="1">Hashboard 02 — thermal / performance fault</option>
                  <option value="2">Hashboard 03 — thermal / performance fault</option>
                </select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <Button variant="ghost" onClick={runSelfTest}>
                  Run self-test
                </Button>
                <Button variant="ghost" onClick={clearFault}>
                  Acknowledge fault
                </Button>
              </div>
              <p className="text-[10px] text-text-muted mt-1">{state.boardFault < 0 ? 'No injected board fault' : `Injected fault: hashboard ${state.boardFault + 1}`}</p>
            </div>
          </Card>

          {/* Mining pool & activity */}
          <Card>
            <CardHeader title="Mining pool & activity" subtitle="SIMULATION ONLY" />
            <div className="space-y-3">
              <div className="grid gap-2 grid-cols-1">
                <KeyValue label="Hardware profile">
                  {config.nominalTH.toFixed(2)} TH/s · {Math.round(config.nominalW).toLocaleString()} W
                </KeyValue>
                <KeyValue label="Pool endpoint">sim.pool.local</KeyValue>
                <KeyValue label="Share difficulty">{((1 + state.hash * 0.15) as number).toFixed(2)}</KeyValue>
                <KeyValue label="Rejected rate">{state.accepted + state.rejected ? ((state.rejected / (state.accepted + state.rejected)) * 100).toFixed(2) : 0}%</KeyValue>
                <KeyValue label="Est. electricity cost">{`${(state.energy * config.costPerKwh).toFixed(3)}`}</KeyValue>
              </div>
              <div className="h-48 overflow-auto border border-border-subtle rounded bg-[#081018cc] p-2 text-[11px] font-mono leading-relaxed">
                {state.events.map((evt, i) => {
                  const cls =
                    evt.cls === 'ok'
                      ? 'text-accent-400'
                      : evt.cls === 'warn'
                        ? 'text-amber-400'
                        : evt.cls === 'bad'
                          ? 'text-red-400'
                          : 'text-text-secondary'
                  return (
                    <div key={i} className={`mb-1 ${cls}`}>
                      {evt.time}  {evt.message}
                    </div>
                  )
                })}
                {state.events.length === 0 && <p className="text-text-muted">No events yet.</p>}
              </div>
            </div>
          </Card>

          <div className="border border-[#69502c] bg-[#211b13] p-3 rounded text-[11px] text-[#cbbda7]">
            All values are locally simulated; no real mining or pool connection. Contract capacity is a normalised
            virtual allocation backed by fleet hardware.
          </div>
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Sub-components
// ---------------------------------------------------------------------------

function MetricCard({
  label,
  unit,
  value,
  trend,
  trendColor,
}: {
  label: string
  unit: string
  value: string | number
  trend: string
  trendColor: string
}) {
  return (
    <Card className="p-3 min-w-0">
      <p className="text-[10px] text-text-secondary">{label}</p>
      <div className="mt-1">
        <span className="font-mono font-semibold text-sm text-text-primary">{value}</span>
        <span className="text-xs text-text-muted ml-1">{unit}</span>
      </div>
      <p className={`mt-1 text-[10px] ${trendColor}`}>{trend}</p>
    </Card>
  )
}

/**
 * Fallback 3D hardware model rendered on canvas.
 * Mirrors the Antminer X9 fallback: chassis shell, three hashboards with chips
 * and heatsinks, front fan bank, service cover with status LED.
 */
const VIEW_ROTATION: Record<'front' | 'rear' | 'left' | 'top' | 'iso', number> = {
  front: 0,
  rear: Math.PI,
  left: -Math.PI / 2,
  top: 0,
  iso: -0.55,
}

function FallbackCanvasModel({
  view,
  state,
  onInspect,
}: {
  view: 'front' | 'rear' | 'left' | 'top' | 'iso'
  state: SimState
  onInspect?: (label: string) => void
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const frameRef = useRef<number>(0)
  // Camera control shared between the render loop and the view prop:
  // target rotation/squash (top view), auto-rotate until first interaction,
  // and wheel zoom — mirroring the X9 stage behaviour.
  const camRef = useRef({ target: VIEW_ROTATION[view], auto: true, zoom: 1, squashTarget: 1 })

  useEffect(() => {
    camRef.current.target = VIEW_ROTATION[view]
    camRef.current.squashTarget = view === 'top' ? 0.55 : 1
    camRef.current.auto = false
  }, [view])

  useEffect(() => {
    const c = canvasRef.current
    if (!c) return
    const ctx = c.getContext('2d')
    if (!ctx) return

    const resize = () => {
      const parent = c.parentElement
      if (!parent) return
      const r = parent.getBoundingClientRect()
      const d = Math.min(window.devicePixelRatio || 1, 2)
      c.width = Math.max(1, Math.round(r.width * d))
      c.height = Math.max(1, Math.round(r.height * d))
    }
    resize()
    window.addEventListener('resize', resize)

    let rotY = -0.55
    let squash = 1
    let coverProgress = 0
    let lastT = performance.now()
    let drag = false
    let px = 0
    let moved = 0

    // Airflow particles drifting front-to-back through the chassis.
    const particles = Array.from({ length: 90 }, () => ({
      x: -210 + Math.random() * 420,
      y: -90 + Math.random() * 200,
      speed: 0.6 + Math.random() * 0.8,
    }))

    const loop = (now: number) => {
      frameRef.current = requestAnimationFrame(loop)
      const dt = Math.min(0.05, (now - lastT) / 1000)
      lastT = now
      const cam = camRef.current
      if (!drag) {
        if (cam.auto && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
          rotY += dt * 0.055
          cam.target = rotY
        } else {
          rotY += (cam.target - rotY) * Math.min(1, dt * 4)
        }
      }
      squash += (cam.squashTarget - squash) * Math.min(1, dt * 4)
      coverProgress += ((state.cover ? 1 : 0) - coverProgress) * Math.min(1, dt * 3.5)
      for (const p of particles) {
        p.x -= dt * (14 + state.fan * 130) * p.speed
        if (p.x < -220) p.x = 220
      }
      draw(ctx, c, rotY, state, { coverProgress, zoom: cam.zoom, squash, particles })
    }
    frameRef.current = requestAnimationFrame(loop)

    const onDown = (e: PointerEvent) => {
      drag = true
      moved = 0
      px = e.clientX
      camRef.current.auto = false
      c.setPointerCapture(e.pointerId)
    }
    const onMove = (e: PointerEvent) => {
      if (!drag) return
      const dx = e.clientX - px
      px = e.clientX
      moved += Math.abs(dx)
      rotY += dx * 0.009
      camRef.current.target = rotY
    }
    const onUp = (e: PointerEvent) => {
      const wasDrag = drag
      drag = false
      if (!wasDrag || moved >= 5) return
      const rect = c.getBoundingClientRect()
      const relY = (e.clientY - rect.top) / Math.max(1, rect.height)
      onInspect?.(
        relY < 0.35 ? 'service cover' : relY < 0.75 ? 'hashboard assembly' : 'cooling / chassis'
      )
    }
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      camRef.current.zoom = clamp(camRef.current.zoom + e.deltaY * -0.0006, 0.7, 1.8)
    }
    c.addEventListener('pointerdown', onDown)
    c.addEventListener('pointermove', onMove)
    c.addEventListener('pointerup', onUp)
    c.addEventListener('wheel', onWheel, { passive: false })

    return () => {
      cancelAnimationFrame(frameRef.current)
      window.removeEventListener('resize', resize)
      c.removeEventListener('pointerdown', onDown)
      c.removeEventListener('pointermove', onMove)
      c.removeEventListener('pointerup', onUp)
      c.removeEventListener('wheel', onWheel)
    }
  }, [state, onInspect])

  return (
    <canvas
      ref={canvasRef}
      aria-label="Virtual miner hardware model"
      style={{ width: '100%', height: '100%', display: 'block', touchAction: 'none', cursor: 'grab' }}
    />
  )
}

interface DrawOptions {
  coverProgress: number
  zoom: number
  squash: number
  particles: { x: number; y: number; speed: number }[]
}

function draw(
  ctx: CanvasRenderingContext2D,
  c: HTMLCanvasElement,
  rotY: number,
  state: SimState,
  opts: DrawOptions = { coverProgress: 0, zoom: 1, squash: 1, particles: [] }
) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  const w = c.width / dpr
  const h = c.height / dpr
  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, c.width, c.height)
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

  const scale = Math.min(w / 720, h / 430) * opts.zoom
  const cx = w * 0.5
  const cy = h * 0.52
  ctx.save()
  ctx.translate(cx, cy)
  ctx.scale(scale, scale)
  ctx.scale(1, opts.squash)
  ctx.rotate(Math.sin(rotY) * 0.12)

  // Glow.
  const glow = ctx.createRadialGradient(0, 40, 20, 0, 40, 260)
  glow.addColorStop(0, '#65778555')
  glow.addColorStop(1, '#10182000')
  ctx.fillStyle = glow
  ctx.fillRect(-360, -220, 720, 440)

  const poly = (pts: number[][], fill: string, stroke = '#a9b7c355') => {
    ctx.beginPath()
    pts.forEach((p, i) => (i === 0 ? ctx.moveTo(p[0], p[1]) : ctx.lineTo(p[0], p[1])))
    ctx.closePath()
    ctx.fillStyle = fill
    ctx.fill()
    ctx.strokeStyle = stroke
    ctx.lineWidth = 2
    ctx.stroke()
  }

  // Perspective chassis shell.
  poly([[-205, -72], [-115, -130], [205, -110], [120, -55]], '#82909b')
  poly([[-205, -72], [120, -55], [120, 105], [-205, 80]], '#303e49')
  poly([[120, -55], [205, -110], [205, 50], [120, 105]], '#1b2731')

  // Exposed board bay.
  poly([[-180, -55], [105, -40], [105, 65], [-180, 47]], '#101a20', '#71818d')
  for (let b = 0; b < 3; b++) {
    const yy = -35 + b * 36
    const boardTemp = state.boards[b] ?? 25
    const hot = boardTemp > 80
    poly([[-158, yy], [80, yy + 10], [80, yy + 30], [-158, yy + 20]], hot ? '#7a2a2a' : '#17603d', hot ? '#b24040' : '#54a878')
    for (let r = 0; r < 2; r++) {
      for (let q = 0; q < 9; q++) {
        const x = -140 + q * 24
        const y = yy + 4 + r * 11
        ctx.fillStyle = '#1a2027'
        ctx.fillRect(x, y, 13, 7)
        ctx.fillStyle = '#b2bac0'
        ctx.fillRect(x + 2, y - 3, 9, 3)
      }
    }
  }

  // Front fan bank.
  for (let f = 0; f < 2; f++) {
    const x = -110 + f * 125
    const y = 105
    const fanSpeed = state.fan > 0 ? state.fan * 8 : 0
    ctx.beginPath()
    ctx.arc(x, y, 34, 0, Math.PI * 2)
    ctx.fillStyle = '#0a1015'
    ctx.fill()
    ctx.strokeStyle = '#87949e'
    ctx.lineWidth = 5
    ctx.stroke()
    for (let b = 0; b < 7; b++) {
      ctx.save()
      ctx.translate(x, y)
      ctx.rotate((state.simTime * fanSpeed + b * (Math.PI * 2 / 7)) % (Math.PI * 2))
      ctx.fillStyle = '#75828b'
      ctx.fillRect(3, -5, 26, 10)
      ctx.restore()
    }
    ctx.beginPath()
    ctx.arc(x, y, 9, 0, Math.PI * 2)
    ctx.fillStyle = '#c0c8ce'
    ctx.fill()
  }

  // Airflow particles (brighter and faster while hashing).
  ctx.fillStyle = state.on ? '#8bc9ed' : '#5a6b78'
  ctx.globalAlpha = state.on ? 0.45 : 0.15
  for (const p of opts.particles) {
    ctx.fillRect(p.x, p.y, 3, 2)
  }
  ctx.globalAlpha = 1

  // Lid / power module with status LED. Lifts when the service cover opens.
  const lidLift = opts.coverProgress * 54
  poly(
    [
      [-205, -72 - lidLift],
      [-115, -130 - lidLift],
      [205, -110 - lidLift],
      [120, -55 - lidLift],
    ],
    opts.coverProgress > 0.05 ? '#7d8b97' : '#64717c'
  )
  ctx.fillStyle = '#e0e5e8'
  ctx.font = 'bold 18px sans-serif'
  ctx.textAlign = 'center'
  ctx.fillText('CRYPTOMINE · SIMULATOR', 0, -91 - lidLift)
  ctx.fillStyle = state.fault ? '#ff6868' : state.on ? '#52d49a' : '#65717c'
  ctx.beginPath()
  ctx.arc(174, -77 - lidLift, 6, 0, Math.PI * 2)
  ctx.fill()
  ctx.restore()
}

