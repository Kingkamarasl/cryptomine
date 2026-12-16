/**
 * Earnings trend chart.
 *
 * Palette validation flagged the green/blue pair as close under deuteranopia and
 * tritanopia simulation, so hue is never the only encoding: each series also has
 * a distinct dash pattern, is named in the key, and is repeated as exact figures
 * in the table below the chart. Units, window and sample size are stated in the
 * caption rather than left implicit.
 */
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

export interface EarningsPoint {
  day: string
  gross: number
  electricity: number
  net: number
}

const SERIES = [
  { key: 'net', label: 'Net reward', color: '#34d399', dash: undefined },
  { key: 'gross', label: 'Gross mined', color: '#38bdf8', dash: '7 4' },
  { key: 'electricity', label: 'Electricity', color: '#fbbf24', dash: '2 4' },
] as const

function formatDay(day: string): string {
  const date = new Date(`${day}T00:00:00Z`)
  if (Number.isNaN(date.getTime())) return day
  return date.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', timeZone: 'UTC' })
}

function TooltipContent({ active, payload, label }: { active?: boolean; payload?: unknown[]; label?: string }) {
  if (!active || !payload?.length) return null
  const rows = payload as { dataKey?: string | number; value?: number; color?: string }[]
  return (
    <div className="rounded-lg border border-border-strong bg-surface-2 p-3 text-xs shadow-xl">
      <p className="mb-2 font-semibold text-text-primary">{label ? formatDay(String(label)) : ''}</p>
      <dl className="space-y-1">
        {SERIES.map((series) => {
          const row = rows.find((entry) => entry.dataKey === series.key)
          if (!row) return null
          return (
            <div key={series.key} className="flex items-center justify-between gap-6">
              <dt className="flex items-center gap-2 text-text-secondary">
                <span
                  aria-hidden="true"
                  className="inline-block h-0.5 w-5"
                  style={{
                    backgroundColor: series.color,
                    // Mirror the dash pattern in the tooltip key too.
                    backgroundImage: series.dash
                      ? `repeating-linear-gradient(90deg, ${series.color} 0 3px, transparent 3px 6px)`
                      : undefined,
                  }}
                />
                {series.label}
              </dt>
              <dd className="tabular font-mono text-text-primary">{Number(row.value ?? 0).toFixed(8)}</dd>
            </div>
          )
        })}
      </dl>
    </div>
  )
}

export function EarningsChart({
  data,
  assetSymbol,
  windowLabel,
}: {
  data: EarningsPoint[]
  assetSymbol: string
  windowLabel: string
}) {
  return (
    <div>
      <div className="h-64 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
            <CartesianGrid stroke="#232f45" strokeDasharray="2 6" vertical={false} />
            <XAxis
              dataKey="day"
              tickFormatter={formatDay}
              stroke="#64748b"
              tick={{ fontSize: 11, fill: '#9aa8c0' }}
              tickLine={false}
              axisLine={{ stroke: '#31405c' }}
              minTickGap={24}
            />
            <YAxis
              stroke="#64748b"
              tick={{ fontSize: 11, fill: '#9aa8c0' }}
              tickLine={false}
              axisLine={false}
              width={76}
              tickFormatter={(value: number) => value.toFixed(5)}
            />
            <Tooltip content={<TooltipContent />} cursor={{ stroke: '#31405c' }} />
            {SERIES.map((series) => (
              <Line
                key={series.key}
                type="monotone"
                dataKey={series.key}
                stroke={series.color}
                strokeWidth={series.key === 'net' ? 2.5 : 1.75}
                strokeDasharray={series.dash}
                dot={false}
                activeDot={{ r: 4, strokeWidth: 0 }}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>

      {/* Key doubles as the secondary encoding: swatch shows the dash pattern. */}
      <ul className="mt-4 flex flex-wrap gap-x-6 gap-y-2">
        {SERIES.map((series) => (
          <li key={series.key} className="flex items-center gap-2 text-xs text-text-secondary">
            <svg width="22" height="8" aria-hidden="true">
              <line
                x1="0"
                y1="4"
                x2="22"
                y2="4"
                stroke={series.color}
                strokeWidth={series.key === 'net' ? 2.5 : 1.75}
                strokeDasharray={series.dash}
              />
            </svg>
            {series.label}
          </li>
        ))}
      </ul>

      <p className="mt-3 text-xs text-text-muted">
        Amounts in {assetSymbol} per {windowLabel}. {data.length} epochs shown. Values vary with network difficulty,
        fleet uptime and coin price; they are not a projected rate.
      </p>
    </div>
  )
}
