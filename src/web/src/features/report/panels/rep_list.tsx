import { useMemo } from 'react'
import { NUM, SectionTitle, StatusChip, type Status } from '@/components/hud/blocks'
import { cueText, repResults } from '@/lib/coach/summary'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import type { Report, Session } from '../useAnalysisData'
import type { PanelDef, PanelProps } from './index'
import strings from './summary.strings'
import { fill } from './top.strings'

type T = Record<keyof typeof strings.en, string>

/** 一列：第幾下、這一下的分數（沒有是 null）、狀態、一行說明（要改哪裡用教練的話，不露代號）。 */
type RepRow = { n: number; score: number | null; status: Status | 'skip'; note: string }

/**
 * 每一下的列：查核後的結果（報告 reps[]）優先；session 裡沒計入、報告沒有的那幾下寫「沒算」；
 * 報告還沒到或讀不到時，計入的寫「檢查中」或「沒有結果」。照第幾下排。
 */
function repRows(session: Session, report: Report | null, reportState: string, lang: Lang, t: T): RepRow[] {
  const results = new Map(report ? repResults(report).map((r) => [r.rep, r]) : [])
  const nums = [...new Set([...session.reps.map((r) => r.rep), ...results.keys()])].sort((a, b) => a - b)
  return nums.map((n): RepRow => {
    const r = results.get(n)
    if (!r) {
      const s = session.reps.find((x) => x.rep === n)
      if (s && !s.counted) return { n, score: null, status: 'skip', note: t.repNotCounted }
      return { n, score: null, status: 'wait', note: reportState === 'missing' ? t.repPending : t.repNone }
    }
    if (r.status === 'unknown') return { n, score: null, status: 'unknown', note: t.repUnseen }
    if (r.status === 'ok') return { n, score: r.score, status: 'ok', note: t.repOk }
    const what = r.fixRules.map((rule) => cueText(report!.exercise, rule, 'fix', lang)).join(t.sep)
    return { n, score: r.score, status: 'fix', note: fill(t.repFix, { what }) }
  })
}

/**
 * 逐下列表（ROY-782）：第幾下、這一下的分數、做對或要改、要改哪裡（教練的話）。點一列影片跳到那一下（進階裡的檢查清單也跟著換）。
 */
function RepList({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { session, report, reportState, playhead } = ctx
  const rows = useMemo(() => repRows(session, report, reportState, lang, t), [session, report, reportState, lang, t])
  return (
    <section data-testid="rep-list">
      <SectionTitle>{t.repsTitle}</SectionTitle>
      <ul className="flex flex-col divide-y divide-current/10">
        {rows.map((r) => (
          <li key={r.n} data-rep-row={r.n} data-status={r.status}>
            <button
              type="button"
              onClick={() => playhead.selectRep(r.n)}
              aria-current={playhead.rep === r.n || undefined}
              className={`flex min-h-(--gc-tap) w-full items-center gap-3 px-1 py-1.5 text-left ${playhead.rep === r.n ? 'bg-current/5' : ''} ${r.status === 'skip' ? 'opacity-50' : ''}`}
            >
              <span className="w-14 shrink-0 text-sm opacity-70">{fill(t.rep, { n: r.n })}</span>
              <span data-rep-score className={`${NUM} w-12 shrink-0 text-right text-[26px]`}>
                {r.score ?? '—'}
              </span>
              <StatusChip status={r.status === 'skip' ? 'unknown' : r.status} className="size-2.5 shrink-0" />
              <span data-rep-note className={`min-w-0 flex-1 text-sm leading-snug ${r.status === 'fix' ? 'text-(--gc-fix)' : ''}`}>
                {r.note}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default { id: 'rep_list', order: 30, Component: RepList } satisfies PanelDef
