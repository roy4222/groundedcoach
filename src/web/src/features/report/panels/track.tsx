import { useLang, useStrings } from '@/lib/i18n'
import { formatValue } from '../format'
import type { PanelDef, PanelProps } from './index'
import strings from './track.strings'

const fill = (s: string, vars: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => vars[k] ?? '')

/** 每下上升與下放各幾秒（series.track.rep_times，後端算好，前端不算新數字）；沒有軌跡時寫「未提供」和原因。 */
function Track({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const track = ctx.series!.track
  const title = track.source === 'dumbbell' ? t.title_dumbbell : t.title_wrist
  if (!track.available) {
    const code = track.unavailable_reason ?? ''
    const known = t[`reason_${code}` as keyof typeof t]
    return (
      <div data-testid="track-panel" data-available="false" className="flex flex-col gap-(--gc-space-1)">
        <h2 className="font-semibold">{title}</h2>
        <p data-testid="track-unavailable" className="text-(--gc-muted)">
          {t.unavailable}
        </p>
        <p data-testid="track-reason" className="text-(length:--gc-text-sm) text-(--gc-muted)">
          {fill(t.reason, { reason: known ?? code })}
        </p>
      </div>
    )
  }
  return (
    <div data-testid="track-panel" data-available="true" className="flex flex-col gap-(--gc-space-1)">
      <h2 className="font-semibold">{title}</h2>
      <table className="w-full text-(length:--gc-text-sm) tabular-nums">
        <thead className="text-(--gc-muted)">
          <tr>
            <th className="py-0.5 text-left font-normal">{t.rep}</th>
            <th className="py-0.5 text-right font-normal">{t.ascent}</th>
            <th className="py-0.5 text-right font-normal">{t.descent}</th>
          </tr>
        </thead>
        <tbody>
          {track.rep_times.map((r) => {
            const current = r.rep === ctx.playhead.rep
            return (
              <tr key={r.rep} data-rep={r.rep} aria-current={current || undefined} className={current ? 'bg-(--gc-status-ok-bg) font-semibold' : ''}>
                <td className="py-0.5">#{r.rep}</td>
                <td data-ascent className="py-0.5 text-right">
                  {formatValue(r.ascent_sec, 'sec', lang)}
                </td>
                <td data-descent className="py-0.5 text-right">
                  {formatValue(r.descent_sec, 'sec', lang)}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.hint}</p>
    </div>
  )
}

export default { id: 'track', order: 45, when: (ctx) => ctx.series !== null, Component: Track } satisfies PanelDef
