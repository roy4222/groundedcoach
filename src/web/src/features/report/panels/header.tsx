import { useMemo } from 'react'
import { TriangleAlert } from 'lucide-react'
import { ScoreHeader } from '@/components/hud/blocks'
import { buildSummary } from '@/lib/coach/summary'
import { useLang, useStrings } from '@/lib/i18n'
import { ReportInvalid } from '../ReportInvalid'
import coachStrings from './coach.strings'
import type { PanelDef, PanelProps } from './index'
import summaryStrings from './summary.strings'
import strings, { fill } from './top.strings'

/**
 * 最上面（ROY-782 總結頁，12/13 Boss 定案）：動作名稱、計入幾下與視角，右邊是這組分數，下面一段 3 句的總結。
 * - 分數：查核後的每一下、每條規則算（lib/coach/score.ts：每一下滿分 100、錯一項扣 5 分，整組取平均；看不清楚的那一下不算）。
 * - 總結：照報告的結構化資料組（lib/coach/summary.ts），不用語言模型的句子、不標查核；語言模型的原句和查核結果在「進階」。
 * 報告還沒到、讀不到、格式有誤時在這裡寫明（AI 教練收進「進階」後，這些提示不能跟著藏起來）。取景不合格時在這裡提醒。
 */
function Header({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const s = useStrings(summaryStrings)
  const c = useStrings(coachStrings)
  const lang = useLang()
  const { session, exerciseName, report, reportState } = ctx
  const summary = useMemo(() => (report ? buildSummary(report, lang) : null), [report, lang])
  const score = summary?.score ?? null
  const { reps_counted: counted, reps_rejected: rejected, dominant_view: view } = session.summary
  const sub = [fill(t.counted, { n: counted }), ...(rejected ? [fill(t.rejected, { n: rejected })] : []), t[`view_${view}`]].join(' · ')
  const framing = session.framing
  const hintKey = framing?.hint_code ? `hint_${framing.hint_code}` : null
  const hint = hintKey && hintKey in t ? t[hintKey as keyof typeof t] : t.hint_generic
  return (
    <div>
      <div data-testid="score" data-score={score ?? ''}>
        <ScoreHeader
          title={exerciseName?.[lang] ?? session.exercise.replace(/_/g, ' ')}
          sub={sub}
          score={score ?? '—'}
          unit={score === null ? undefined : s.unit}
          label={summary && score === null ? s.scoreNone : s.scoreLabel}
        />
      </div>
      {summary && (
        <p
          data-testid="summary"
          data-mode={summary.mode}
          className="mt-3 rounded-lg border-l-4 border-(--gc-accent) bg-(--gc-stage)/30 px-4 py-3 text-[17px] leading-relaxed"
        >
          {summary.text}
        </p>
      )}
      {score !== null && <p className="mt-1.5 text-xs opacity-50">{s.scoreNote}</p>}
      {reportState === 'missing' && <p className="mt-2 text-sm opacity-60">{c.missing}</p>}
      {reportState === 'error' && (
        <p role="alert" className="mt-2 text-sm text-(--gc-fix)">
          {c.error}
        </p>
      )}
      {reportState === 'invalid' && <ReportInvalid ctx={ctx} />}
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
