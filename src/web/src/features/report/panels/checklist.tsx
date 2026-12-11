import { useEffect } from 'react'
import { useStrings } from '@/lib/i18n'
import { CheckRow, focusCheck, useCheckFocus } from '../CheckRow'
import type { PanelDef, PanelProps } from './index'
import strings from './checklist.strings'

/**
 * 這一下的檢查清單：報告的 reps[].checks[] 每列照單顯示（D6b5 產生），前端不自己組。
 * 「這一下」跟著播放頭；建議裡的連結點了會切到那一下並標亮那一列。
 */
function Checklist({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const { report, session, playhead } = ctx
  const focus = useCheckFocus()
  useEffect(() => () => focusCheck(null), [])
  const repNo = playhead.rep ?? report?.reps[0]?.rep ?? null
  const rep = report?.reps.find((r) => r.rep === repNo)
  // 換到別的一下（自己點色塊、播放經過）就不再標亮；回來時不會突然又捲過去
  const stale = focus.checkId !== null && !rep?.checks.some((c) => c.check_id === focus.checkId)
  useEffect(() => {
    if (stale) focusCheck(null)
  }, [stale])
  if (!report) return null
  const counted = session.reps.find((r) => r.rep === repNo)?.counted ?? true
  return (
    <div data-testid="checklist" data-rep={repNo ?? ''} className="flex flex-col gap-(--gc-space-2)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">
        {t.title}
        {repNo !== null && <span className="ml-(--gc-space-2) font-normal text-(--gc-muted)">#{repNo}</span>}
      </h2>
      {rep ? (
        <ul className="flex flex-col divide-y divide-(--gc-border)">
          {rep.checks.map((c) => (
            <CheckRow key={c.check_id} check={c} report={report} highlighted={focus.checkId === c.check_id} />
          ))}
        </ul>
      ) : (
        <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{repNo !== null && !counted ? t.notCounted : t.noRep}</p>
      )}
    </div>
  )
}

export default { id: 'checklist', order: 70, when: (ctx) => ctx.report !== null, Component: Checklist } satisfies PanelDef
