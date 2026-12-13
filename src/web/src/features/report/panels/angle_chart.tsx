import { useMemo } from 'react'
import { AngleCurve, type CurveBand } from '@/components/hud/AngleCurve'
import { SectionTitle } from '@/components/hud/blocks'
import type { CurvePoint } from '@/components/hud/geometry'
import { labelOf } from '@/lib/coach/zh'
import { useLang, useStrings } from '@/lib/i18n'
import { formatSec } from '../format'
import type { Series } from '../useAnalysisData'
import strings from './chart.strings'
import type { PanelDef, PanelProps } from './index'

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

/** 曲線的上下界：資料範圍上下各留 8%（至少 2）。 */
function yRange(points: readonly CurvePoint[]): [number, number] | null {
  const values = points.flatMap((p) => (p.v === null ? [] : [p.v]))
  if (!values.length) return null
  const lo = Math.min(...values)
  const hi = Math.max(...values)
  const pad = Math.max(2, (hi - lo) * 0.08)
  return [lo - pad, hi + pad]
}

/**
 * 整組的角度曲線（共用 HUD 曲線）：計次用的角度，每個計入的下一條色帶（要改的那下用橘色）；
 * 游標跟著影片；點曲線影片跳過去。路徑只在資料變時重算，播放頭每幀只動那條直線。
 */
function AngleChart({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const series = ctx.series!
  const { playhead, session, report } = ctx
  const key = useMemo(() => countingAngle(series) ?? '', [series])
  const meta = series.angle_meta.find((a) => a.key === key)
  const points = useMemo<CurvePoint[]>(() => series.frames.map((f) => ({ t: f.t_sec, v: f.angles[key] ?? null })), [series, key])
  const range = useMemo(() => yRange(points), [points])
  const bands = useMemo<CurveBand[]>(() => {
    const status = new Map(report?.reps.map((r) => [r.rep, r.status]))
    return session.reps.filter((r) => r.counted).map((r) => ({ n: r.rep, a: r.t_start, b: r.t_end, tone: status.get(r.rep) === 'fix' ? 'fix' : 'ok' }))
  }, [session, report])
  const duration = playhead.duration || series.duration_sec
  return (
    <section data-testid="chart" data-angle={key} data-duration={duration}>
      <SectionTitle
        right={
          <span data-testid="chart-time" className="tabular-nums">
            {formatSec(playhead.t)} / {formatSec(duration)}
          </span>
        }
      >
        {labelOf('angle', key, lang, meta?.label)}
      </SectionTitle>
      {range ? (
        <AngleCurve points={points} bands={bands} t={playhead.t} t1={duration} yMin={range[0]} yMax={range[1]} onSeek={playhead.seek} />
      ) : (
        <p className="text-sm opacity-60">{t.noData}</p>
      )}
      <p className="mt-1 text-xs opacity-50">{t.chartHint}</p>
    </section>
  )
}

/** ROY-782：原始數字（角度曲線）搬進「進階」。 */
export default {
  id: 'angle_chart',
  order: 160,
  zone: 'details',
  when: (ctx) => (ctx.series?.angle_meta.length ?? 0) > 0,
  Component: AngleChart,
} satisfies PanelDef
