import { TriangleAlert } from 'lucide-react'
import { ScoreHeader } from '@/components/hud/blocks'
import { passCounts, passRate } from '@/lib/coach/lines'
import { useLang, useStrings } from '@/lib/i18n'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

/**
 * 分數標頭：動作名稱、計入幾下與視角，右邊是檢查通過率（判得出的檢查裡通過的比例），下面一行寫怎麼算（通過幾項 ÷ 判得出幾項）。
 * 報告還沒到或讀不到時是「—」；有報告但一條都判不出時是「—」加「看不到」。取景不合格時在這裡提醒（照 hint_code 對字串）。
 */
function Header({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { session, exerciseName, report } = ctx
  const rate = report ? passRate(report) : null
  const counts = report ? passCounts(report) : null
  const { reps_counted: counted, reps_rejected: rejected, dominant_view: view } = session.summary
  const sub = [fill(t.counted, { n: counted }), ...(rejected ? [fill(t.rejected, { n: rejected })] : []), t[`view_${view}`]].join(' · ')
  const framing = session.framing
  const hintKey = framing?.hint_code ? `hint_${framing.hint_code}` : null
  const hint = hintKey && hintKey in t ? t[hintKey as keyof typeof t] : t.hint_generic
  return (
    <div data-testid="score" data-score={rate === null ? '' : Math.round(rate * 100)}>
      <ScoreHeader
        title={exerciseName?.[lang] ?? session.exercise.replace(/_/g, ' ')}
        sub={sub}
        score={rate === null ? '—' : Math.round(rate * 100)}
        unit={rate === null ? undefined : '%'}
        label={report && rate === null ? t.passRateNone : t.passRate}
      />
      {/* 通過率怎麼算（P1-9）：照 lib/coach/lines.ts 的 passCounts 寫實際的分子分母 */}
      {counts && counts.judged > 0 && (
        <p data-testid="pass-rate-note" className="mt-1 text-xs opacity-60">
          {fill(t.passRateNote, counts)}
        </p>
      )}
      {framing && !framing.ok && (
        <p data-testid="framing-hint" className="mt-3 flex items-start gap-2 rounded-md bg-(--gc-fix)/15 p-2 text-sm text-(--gc-fix)">
          <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          {hint}
        </p>
      )}
    </div>
  )
}

export default { id: 'header', order: 10, Component: Header } satisfies PanelDef
