/**
 * ASIC / GPU / CPU reference profiles.
 *
 * Figures are indicative class characteristics compiled from manufacturers'
 * published specifications. Mining performance is algorithm-dependent, and
 * firmware, overclock, cooling and uptime move real numbers substantially.
 * Nothing here is live availability, a hashrate guarantee or a yield promise.
 */
export type HardwareClass = 'asic' | 'gpu' | 'cpu'

export interface HardwareModel {
  model: string
  maker: string
  performance: string
  power: string
  detail: string
}

export interface HardwareProfile {
  id: HardwareClass
  label: string
  tagline: string
  algorithm: string
  image: string
  summary: string
  classHashrate: string
  classPower: string
  classEfficiency: string
  bestFor: string
  strengths: string[]
  limits: string[]
  models: HardwareModel[]
}

export const HARDWARE_PROFILES: HardwareProfile[] = [
  {
    id: 'asic',
    label: 'ASIC',
    tagline: 'Single-algorithm silicon',
    algorithm: 'SHA-256 · Scrypt · Equihash',
    image: '/hardware/asic.svg',
    summary:
      'Application-specific chips built for one proof-of-work. They deliver the highest hashrate per watt and the highest heat density, but cannot be repurposed when the algorithm or network changes.',
    classHashrate: '100–400 TH/s per unit',
    classPower: '3–5 kW per unit',
    classEfficiency: '14–22 J/TH',
    bestFor: 'Industrial SHA-256 and other ASIC-mined networks',
    strengths: [
      'Highest raw hashrate',
      'Best energy efficiency',
      'Purpose-built cooling and firmware',
    ],
    limits: [
      'Single algorithm',
      'High site power and heat load',
      'Obsolescence risk when hardware generations improve',
    ],
    models: [
      {
        model: 'Antminer S21',
        maker: 'Bitmain',
        performance: '200 TH/s',
        power: '3,500 W · 17.5 J/TH',
        detail: 'Current-generation air-cooled SHA-256 reference point.',
      },
      {
        model: 'Whatsminer M60S',
        maker: 'MicroBT',
        performance: '186 TH/s',
        power: '3,441 W · 18.5 J/TH',
        detail: 'Comparable efficiency class with a different control board and firmware stack.',
      },
      {
        model: 'Antminer S19 XP',
        maker: 'Bitmain',
        performance: '140 TH/s',
        power: '3,010 W · 21.5 J/TH',
        detail: 'Previous-generation benchmark still widely deployed in hosting fleets.',
      },
      {
        model: 'Avalon A1466',
        maker: 'Canaan',
        performance: '150 TH/s',
        power: '3,230 W · 21.5 J/TH',
        detail: 'Air-cooled alternative with a long production history.',
      },
    ],
  },
  {
    id: 'gpu',
    label: 'GPU rig',
    tagline: 'Memory-hard parallel compute',
    algorithm: 'Ethash · KawPow · multi-algorithm',
    image: '/hardware/gpu.svg',
    summary:
      'Parallel shader cores with large memory bandwidth. GPUs are flexible across memory-hard algorithms and retain resale value, but are less efficient than ASICs on dedicated proof-of-work and add driver, thermal and riser complexity.',
    classHashrate: 'Algorithm-dependent',
    classPower: '1.5–3.6 kW per rig',
    classEfficiency: 'Memory-bandwidth bound',
    bestFor: 'Memory-hard coins and multi-algorithm switching',
    strengths: [
      'Works across many algorithms',
      'Resellable general-purpose hardware',
      'Granular scaling and easy replacement',
    ],
    limits: [
      'Lower efficiency on ASIC-mined chains',
      'Higher unit cost per hash',
      'Driver, riser and thermal complexity',
    ],
    models: [
      {
        model: '8× RTX 4090 rig',
        maker: 'NVIDIA',
        performance: '~1 GH/s Ethash class',
        power: '3.0–3.6 kW per rig',
        detail: '24 GB GDDR6X per card; high memory bandwidth, highest current GPU efficiency.',
      },
      {
        model: '6× RTX 3090 rig',
        maker: 'NVIDIA',
        performance: '~700 MH/s Ethash class',
        power: '1.8–2.1 kW per rig',
        detail: '24 GB per card; strong memory capacity, older generation efficiency.',
      },
      {
        model: '12× RTX 3060 Ti rig',
        maker: 'NVIDIA',
        performance: '~700 MH/s Ethash class',
        power: '1.5–1.8 kW per rig',
        detail: '8 GB cards; dense and inexpensive, but more units to monitor and cool.',
      },
    ],
  },
  {
    id: 'cpu',
    label: 'CPU node',
    tagline: 'General-purpose cores',
    algorithm: 'RandomX · Yescrypt',
    image: '/hardware/cpu.svg',
    summary:
      'General-purpose cores with large caches. CPUs are the least efficient way to mine ASIC-dominated networks, but they are well suited to CPU-only algorithms, validation, and infrastructure roles alongside a mining fleet.',
    classHashrate: '10–100 kH/s per node',
    classPower: '100–400 W per node',
    classEfficiency: 'Cache and memory bound',
    bestFor: 'CPU-only algorithms and supporting infrastructure',
    strengths: [
      'Available and serviceable everywhere',
      'Handles validation and infrastructure roles',
      'Lowest hardware footprint per node',
    ],
    limits: [
      'Lowest mining throughput',
      'Poor efficiency for dedicated proof-of-work',
      'Cache-sensitive performance',
    ],
    models: [
      {
        model: 'EPYC 7742',
        maker: 'AMD',
        performance: '~50–65 kH/s RandomX class',
        power: '225 W TDP · 64C/128T',
        detail: 'Large L3 cache makes it a benchmark server CPU for RandomX.',
      },
      {
        model: 'Ryzen 9 7950X',
        maker: 'AMD',
        performance: '~20–25 kH/s RandomX class',
        power: '170 W TDP · 16C/32T',
        detail: 'Desktop-class node; efficient per core, easier to cool than a server board.',
      },
      {
        model: 'Xeon Gold 6248',
        maker: 'Intel',
        performance: '~20–30 kH/s RandomX class',
        power: '150 W TDP · 20C/40T',
        detail: 'Common used-market server platform for CPU-only experiments.',
      },
    ],
  },
]

export const HARDWARE_BY_CLASS: Record<HardwareClass, HardwareProfile> = {
  asic: HARDWARE_PROFILES[0],
  gpu: HARDWARE_PROFILES[1],
  cpu: HARDWARE_PROFILES[2],
}

export function hardwareProfile(value: string | null | undefined): HardwareProfile {
  if (value === 'gpu' || value === 'cpu') return HARDWARE_BY_CLASS[value]
  return HARDWARE_BY_CLASS.asic
}

/**
 * Only same-origin absolute paths or https URLs may be used as catalogue
 * images. Anything else (javascript:, data:, protocol-relative, arbitrary
 * schemes from a less-trusted editor) falls back to bundled artwork.
 */
function isSafeImageUrl(url: string): boolean {
  if (url.startsWith('/') && !url.startsWith('//')) return true
  try {
    return new URL(url).protocol === 'https:'
  } catch {
    return false
  }
}

export function hardwareImage(value: string | null | undefined, imageUrl?: string | null): string {
  const candidate = imageUrl?.trim() ?? ''
  if (candidate && isSafeImageUrl(candidate)) return candidate
  return hardwareProfile(value).image
}

/** Sandbox rows do not carry a hardware class; infer one from the algorithm. */
export function classifyAlgorithm(algorithm: string | null | undefined): HardwareClass {
  const value = (algorithm ?? '').toLowerCase()
  if (['ethash', 'etchash', 'kawpow', 'kheavyhash', 'autolykos', 'flux'].some((item) => value.includes(item))) {
    return 'gpu'
  }
  if (['randomx', 'yescrypt', 'cryptonight', 'ghostrider'].some((item) => value.includes(item))) {
    return 'cpu'
  }
  return 'asic'
}

/** Human-readable rows for the free-form `specs` JSON on a SKU. */
export function hardwareSpecRows(specs: Record<string, unknown> | null | undefined): { label: string; value: string }[] {
  if (!specs) return []
  const labels: Record<string, string> = {
    manufacturer: 'Manufacturer',
    model: 'Reference model',
    release_year: 'Release year',
    cooling: 'Cooling',
    noise_db: 'Noise class',
    dimensions_mm: 'Dimensions',
    indicative_hashrate: 'Indicative hashrate',
    indicative_power_w: 'Indicative power',
    indicative_efficiency_jth: 'Indicative efficiency',
    real_world_hashrate: 'Real-world hashrate',
    gpu_count: 'GPU count',
    memory_per_card: 'Memory per card',
    cores: 'Cores / threads',
    algorithm_note: 'Algorithm note',
  }
  return Object.entries(specs)
    .filter(([key, value]) => key in labels && value !== null && value !== '' && typeof value !== 'object')
    .map(([key, value]) => ({ label: labels[key], value: String(value) }))
}
