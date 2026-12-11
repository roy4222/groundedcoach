import { useStrings } from '@/lib/i18n'
import { phaseAt } from '../frames'
import type { PanelDef, PanelProps } from './index'
import strings from './top.strings'

const PHASES = ['ascent', 'top', 'descent', 'bottom'] as const

/** 四格階段燈：依 series 的 reps[].phases 與目前時間亮燈（文字＋粗框，不只靠顏色）。 */
function Phase({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const active = ctx.series ? phaseAt(ctx.series, ctx.playhead.t) : null
  return (
    <div className="flex flex-col gap-(--gc-space-2)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">{t.phases}</h2>
      <ol className="grid grid-cols-4 gap-(--gc-space-1)">
        {PHASES.map((name) => {
          const on = active === name
          return (
            <li
              key={name}
              data-phase={name}
              data-active={on}
              aria-current={on ? 'step' : undefined}
              className={`rounded-(--gc-radius) border-2 px-(--gc-space-1) py-(--gc-space-2) text-center text-(length:--gc-text-sm) ${on ? 'border-(--gc-accent) bg-(--gc-accent) font-semibold text-(--gc-accent-fg)' : 'border-(--gc-border) text-(--gc-muted)'}`}
            >
              {t[`phase_${name}`]}
            </li>
          )
        })}
      </ol>
    </div>
  )
}

export default { id: 'phase', order: 20, when: (ctx) => ctx.series !== null, Component: Phase } satisfies PanelDef
