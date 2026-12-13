import { useMemo } from 'react'
import { BigAngle, Phases } from '@/components/hud/blocks'
import { labelOf } from '@/lib/coach/zh'
import { useLang, useStrings } from '@/lib/i18n'
import { nearestFrame, phaseAt } from '../frames'
import { countingAngle } from './angle_chart'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

const PHASES = ['ascent', 'top', 'descent', 'bottom'] as const

/** 大角度＋階段：游標那一幀計次用的角度（不內插）、現在在哪個階段（依 series 的 reps[].phases）。 */
function Phase({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const series = ctx.series!
  const key = useMemo(() => countingAngle(series), [series])
  const meta = series.angle_meta.find((a) => a.key === key)
  const value = key ? (nearestFrame(series, ctx.playhead.t)?.angles[key] ?? null) : null
  const active = phaseAt(series, ctx.playhead.t)
  const name = (p: (typeof PHASES)[number]) => labelOf('phase', p, lang, t[`phase_${p}`])
  const angle = key ? labelOf('angle', key, lang, meta?.label) : ''
  return (
    <section data-testid="big-angle" data-phase-active={active ?? ''} data-value={value ?? ''}>
      <BigAngle value={value} label={fill(t.angleAtCursor, { angle })} phase={active ? name(active) : '—'} />
      <Phases names={PHASES.map(name)} active={active ? name(active) : undefined} />
    </section>
  )
}

/** ROY-782：原始數字（角度）搬進「進階」。 */
export default { id: 'phase', order: 150, zone: 'details', when: (ctx) => ctx.series !== null, Component: Phase } satisfies PanelDef
