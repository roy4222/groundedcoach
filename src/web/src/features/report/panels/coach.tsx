import { useMemo } from 'react'
import { CoachColumn } from '@/components/hud/CoachColumn'
import { coachLines } from '@/lib/coach/lines'
import { useLang } from '@/lib/i18n'
import type { PanelDef, PanelProps } from './index'

/**
 * AI 教練的原句（進階裡）：lib/coach 的句子整理（要改 → 小提醒 → 這組 → 做得好 → 下一組），每句標查核結果、被攔下的劃掉，下面一行依據。
 * ROY-782：主畫面改成分數＋一段總結（照結構化資料組），這些語言模型寫的句子和查核結果搬到「進階」，內容不變。
 * 報告還沒好、讀不到、格式有誤的提示也搬到最上面的分數那一塊（header.tsx），這裡只放句子。
 */
function Coach({ ctx }: PanelProps) {
  const lang = useLang()
  const { report, reportState } = ctx
  const lines = useMemo(() => (report ? coachLines(report, lang) : []), [report, lang])
  return (
    <div data-testid="coach" data-report={reportState}>
      <CoachColumn lines={lines} />
    </div>
  )
}

export default { id: 'coach', order: 110, zone: 'details', Component: Coach } satisfies PanelDef
