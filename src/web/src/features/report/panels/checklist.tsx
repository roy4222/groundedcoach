import { useEffect } from 'react'
import { SectionTitle } from '@/components/hud/blocks'
import { useStrings } from '@/lib/i18n'
import { CheckRow, focusCheck, useCheckFocus } from '../CheckRow'
import type { PanelDef, PanelProps } from './index'
import strings from './checklist.strings'
import { fill } from './top.strings'

/**
 * 這一下的檢查（細節收合裡）：報告的 reps[].checks[] 每列照單顯示（量到的值、門檻、模型、規則和模型一致與否），前端不自己組。
 * 「這一下」跟著播放頭。
 */
function Checklist({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const { report, session, playhead } = ctx
  const focus = useCheckFocus()
  useEffect(() => () => focusCheck(null), [])
  const repNo = playhead.rep ?? report?.reps[0]?.rep ?? null
  const rep = report?.reps.find((r) => r.rep === repNo)
  // 換到別的一下（自己點小卡、播放經過）就不再標亮；回來時不會突然又捲過去
  const stale = focus.checkId !== null && !rep?.checks.some((c) => c.check_id === focus.checkId)
  useEffect(() => {
    if (stale) focusCheck(null)
  }, [stale])
  if (!report) return null
  const counted = session.reps.find((r) => r.rep === repNo)?.counted ?? true
  return (
    <section data-testid="checklist" data-rep={repNo ?? ''}>
      <SectionTitle>{repNo === null ? t.titleNone : fill(t.title, { n: repNo })}</SectionTitle>
      {rep ? (
        <ul className="flex flex-col divide-y divide-current/10">
          {rep.checks.map((c) => (
            <CheckRow key={c.check_id} check={c} report={report} highlighted={focus.checkId === c.check_id} />
          ))}
        </ul>
      ) : (
        <p className="text-sm opacity-60">{repNo !== null && !counted ? t.notCounted : t.noRep}</p>
      )}
    </section>
  )
}

export default { id: 'checklist', order: 130, zone: 'details', when: (ctx) => ctx.report !== null, Component: Checklist } satisfies PanelDef
