import { SectionTitle } from '@/components/hud/blocks'
import { labelOf } from '@/lib/coach/zh'
import { useLang, useStrings } from '@/lib/i18n'
import { formatSec, formatValue } from '../format'
import { jointVisible, nearestFrame } from '../frames'
import strings from './chart.strings'
import type { PanelDef, PanelProps } from './index'

/** 游標那一幀（細節收合裡）：每個有編號的角度一列（編號、名稱、數值），和影片上的編號一一對應；沒編號的排後面。數值不內插。 */
function FrameValues({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const series = ctx.series!
  const frame = nearestFrame(series, ctx.playhead.t)
  const rows = [...series.angle_meta.filter((a) => a.marker), ...series.angle_meta.filter((a) => !a.marker)]
  return (
    <section data-testid="frame-values">
      <SectionTitle right={frame && <span className="tabular-nums">{formatSec(frame.t_sec)}</span>}>{t.frameValues}</SectionTitle>
      <ul className="flex flex-col gap-1.5">
        {rows.map((a) => {
          const value = frame?.angles[a.key] ?? null
          const anchor = a.anchor ? series.keypoint_names.indexOf(a.anchor) : -1
          const why = value === null && frame ? (anchor >= 0 && !jointVisible(frame, anchor) ? t.jointHidden : t.notMeasured) : null
          return (
            <li key={a.key} data-angle={a.key} className="flex items-center gap-2.5">
              <span data-marker className="w-6 shrink-0 text-center font-semibold">
                {a.marker ?? '·'}
              </span>
              <span className="min-w-0 flex-1 text-[15px]">{labelOf('angle', a.key, lang, a.label ?? a.key)}</span>
              <span className="flex shrink-0 flex-col items-end">
                <span data-value className="font-(family-name:--gc-font-num) text-[22px] font-bold leading-none tabular-nums">
                  {formatValue(value, a.unit, lang)}
                </span>
                {why && <span className="text-xs opacity-60">{why}</span>}
              </span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

export default { id: 'frame_values', order: 70, zone: 'details', when: (ctx) => ctx.series !== null, Component: FrameValues } satisfies PanelDef
