import { useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import { useLang, useStrings } from '@/lib/i18n'
import { formatSec, formatValue } from '../format'
import { nearestFrame } from '../frames'
import type { Series } from '../useAnalysisData'
import type { PanelDef, PanelProps } from './index'
import strings from './chart.strings'

const H = 180
const PAD = { left: 40, right: 10, top: 20, bottom: 20 }

/** 預設畫計次用的角度：每一幀的 counter_value 跟哪個角度一樣就是它（整組都是 null 的角度不算）；找不到就用第一個。 */
export function countingAngle(series: Series): string | null {
  const keys = series.angle_meta.map((a) => a.key)
  const frames = series.frames.filter((f) => f.counter_value != null)
  const match = keys.find(
    (k) =>
      frames.some((f) => f.angles[k] != null) &&
      frames.every((f) => f.angles[k] == null || f.angles[k] === f.counter_value),
  )
  return match ?? keys[0] ?? null
}

/** 曲線路徑：值是 null 的地方斷開（新的一段從 M 開始），不連線。 */
export function linePath(points: { t: number; v: number | null }[], x: (t: number) => number, y: (v: number) => number): string {
  let d = ''
  let pen = false
  for (const p of points) {
    if (p.v === null) {
      pen = false
      continue
    }
    d += `${pen ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`
    pen = true
  }
  return d
}

/** 整組的角度曲線：每一下一個色帶並標號；已播放上色、未播放灰；游標跟影片；點或拖就 seek。手寫 SVG。 */
function AngleChart({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const series = ctx.series!
  const { playhead } = ctx
  const boxRef = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(320)
  const [key, setKey] = useState(() => countingAngle(series) ?? '')
  const meta = series.angle_meta.find((a) => a.key === key)

  useLayoutEffect(() => {
    const el = boxRef.current
    if (!el) return
    const measure = () => setWidth(Math.max(200, el.clientWidth))
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const duration = playhead.duration || series.duration_sec
  const x0 = PAD.left
  const x1 = width - PAD.right
  const x = (s: number) => x0 + (Math.min(Math.max(s, 0), duration) / duration) * (x1 - x0)

  const chart = useMemo(() => {
    const points = series.frames.map((f) => ({ t: f.t_sec, v: f.angles[key] ?? null }))
    const values = points.flatMap((p) => (p.v === null ? [] : [p.v]))
    if (values.length === 0) return null
    const lo = Math.min(...values)
    const hi = Math.max(...values)
    const pad = Math.max(2, (hi - lo) * 0.08)
    const y = (v: number) => PAD.top + (1 - (v - (lo - pad)) / (hi - lo + 2 * pad)) * (H - PAD.top - PAD.bottom)
    return { d: linePath(points, x, y), lo, hi, y }
    // x 只跟寬度與長度有關
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [series, key, width, duration])

  const seekAt = (e: PointerEvent<SVGRectElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    playhead.seek(((e.clientX - r.left) / r.width) * duration)
  }

  const cx = x(playhead.t)
  const now = nearestFrame(series, playhead.t)?.angles[key] ?? null
  const unit = meta?.unit ?? 'deg'
  return (
    <div className="flex flex-col gap-(--gc-space-2)">
      <div className="flex flex-wrap items-center justify-between gap-(--gc-space-2)">
        <h2 data-testid="chart-title" className="text-(length:--gc-text-sm) font-semibold">
          {meta?.marker ? `${meta.marker} ` : ''}
          {meta?.label ?? key}
          <span data-testid="chart-time" className="ml-(--gc-space-2) font-normal tabular-nums text-(--gc-muted)">
            {formatSec(playhead.t)} / {formatSec(duration)}
          </span>
        </h2>
        <label className="flex items-center gap-(--gc-space-1) text-(length:--gc-text-xs)">
          <span className="sr-only">{t.angle}</span>
          <select
            data-testid="chart-angle"
            value={key}
            onChange={(e) => setKey(e.currentTarget.value)}
            className="h-8 max-w-48 rounded border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-1)"
          >
            {series.angle_meta.map((a) => (
              <option key={a.key} value={a.key}>
                {a.marker ? `${a.marker} ` : ''}
                {a.label ?? a.key}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div ref={boxRef} className="w-full">
        {chart ? (
          <svg
            data-testid="chart-svg"
            data-x0={x0}
            data-x1={x1}
            data-duration={duration}
            viewBox={`0 0 ${width} ${H}`}
            width={width}
            height={H}
            role="img"
            aria-label={`${t.chart}: ${meta?.label ?? key}`}
            className="block max-w-full touch-none select-none"
          >
            <defs>
              <clipPath id="gc-played">
                <rect x={0} y={0} width={Math.max(0, cx)} height={H} />
              </clipPath>
            </defs>
            {series.reps.map((r, i) => (
              <g key={r.rep}>
                <rect
                  x={x(r.t_start)}
                  y={PAD.top}
                  width={Math.max(1, x(r.t_end) - x(r.t_start))}
                  height={H - PAD.top - PAD.bottom}
                  className={i % 2 ? 'fill-(--gc-accent)/10' : 'fill-(--gc-accent)/20'}
                />
                <text x={(x(r.t_start) + x(r.t_end)) / 2} y={PAD.top - 6} textAnchor="middle" className="fill-(--gc-fg) text-[10px]">
                  {r.rep}
                </text>
              </g>
            ))}
            <text x={PAD.left - 4} y={chart.y(chart.hi) + 3} textAnchor="end" className="fill-(--gc-muted) text-[10px]">
              {formatValue(chart.hi, unit, lang)}
            </text>
            <text x={PAD.left - 4} y={chart.y(chart.lo) + 3} textAnchor="end" className="fill-(--gc-muted) text-[10px]">
              {formatValue(chart.lo, unit, lang)}
            </text>
            <text x={x0} y={H - 5} className="fill-(--gc-muted) text-[10px]">0 s</text>
            <text x={x1} y={H - 5} textAnchor="end" className="fill-(--gc-muted) text-[10px]">
              {formatSec(duration)}
            </text>
            <path data-testid="chart-line" d={chart.d} fill="none" strokeWidth={2} className="stroke-(--gc-border)" />
            <path data-testid="chart-line-played" d={chart.d} fill="none" strokeWidth={2.5} clipPath="url(#gc-played)" className="stroke-(--gc-accent)" />
            <line data-testid="chart-cursor" x1={cx} x2={cx} y1={PAD.top} y2={H - PAD.bottom} strokeWidth={2} className="stroke-(--gc-fg)" />
            <text
              x={cx > width / 2 ? cx - 4 : cx + 4}
              y={PAD.top + 10}
              textAnchor={cx > width / 2 ? 'end' : 'start'}
              className="fill-(--gc-fg) text-[11px] font-semibold"
            >
              {formatValue(now, unit, lang)}
            </text>
            <rect
              data-testid="chart-plot"
              x={x0}
              y={PAD.top}
              width={x1 - x0}
              height={H - PAD.top - PAD.bottom}
              fill="transparent"
              className="cursor-pointer"
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture(e.pointerId)
                seekAt(e)
              }}
              onPointerMove={(e) => {
                if (e.currentTarget.hasPointerCapture(e.pointerId)) seekAt(e)
              }}
            />
          </svg>
        ) : (
          <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.noData}</p>
        )}
      </div>
      <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.chartHint}</p>
    </div>
  )
}

export default {
  id: 'angle_chart',
  order: 40,
  when: (ctx) => (ctx.series?.angle_meta.length ?? 0) > 0,
  Component: AngleChart,
} satisfies PanelDef
