import { useLang, useStrings } from '@/lib/i18n'
import { formatValue } from '../format'
import { jointVisible, nearestFrame } from '../frames'
import type { PanelDef, PanelProps } from './index'
import strings from './chart.strings'

/** 游標那一幀：每個有編號的角度一列（編號、名稱、數值），和影片上的編號一一對應；沒編號的排後面。數值不內插。 */
function FrameValues({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const series = ctx.series!
  const frame = nearestFrame(series, ctx.playhead.t)
  const rows = [...series.angle_meta.filter((a) => a.marker), ...series.angle_meta.filter((a) => !a.marker)]
  return (
    <div className="flex flex-col gap-(--gc-space-2)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">
        {t.frameValues}
        {frame && <span className="ml-(--gc-space-2) font-normal tabular-nums text-(--gc-muted)">{frame.t_sec.toFixed(2)} s</span>}
      </h2>
      <ul className="flex flex-col divide-y divide-(--gc-border)">
        {rows.map((a) => {
          const value = frame?.angles[a.key] ?? null
          const anchor = a.anchor ? series.keypoint_names.indexOf(a.anchor) : -1
          const why = value === null && frame ? (anchor >= 0 && !jointVisible(frame, anchor) ? t.jointHidden : t.notMeasured) : null
          return (
            <li key={a.key} data-angle={a.key} className="flex items-baseline gap-(--gc-space-2) py-(--gc-space-1)">
              <span data-marker className="w-6 shrink-0 text-center font-semibold">
                {a.marker ?? '·'}
              </span>
              <span className="min-w-0 flex-1 text-(length:--gc-text-sm) text-(--gc-muted)">{a.label ?? a.key}</span>
              <span className="flex shrink-0 flex-col items-end">
                <span data-value className="font-semibold tabular-nums">
                  {formatValue(value, a.unit, lang)}
                </span>
                {why && <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{why}</span>}
              </span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export default { id: 'frame_values', order: 60, when: (ctx) => ctx.series !== null, Component: FrameValues } satisfies PanelDef
