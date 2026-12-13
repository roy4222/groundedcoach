import { SectionTitle, type Status } from '@/components/hud/blocks'
import { RepStrip, type RepCard } from '@/components/hud/RepStrip'
import { labelOf } from '@/lib/coach/zh'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import type { Report, Session } from '../useAnalysisData'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

type T = Record<keyof typeof strings.en, string>
const OUTCOME: Record<Report['reps'][number]['checks'][number]['outcome'], Status> = { ok: 'ok', fix: 'fix', undecidable: 'unknown' }

/** 沒計入的原因：中文照對照表（幅度不完整、鏡頭看不清楚、組外的動作），英文照字串檔；不認得的寫「沒計入」。 */
function rejectText(t: T, lang: Lang, code: string | null): string {
  if (!code) return t.reject_generic
  const key = `reject_${code}`
  return labelOf('reject', code, lang, key in t ? t[key as keyof T] : t.reject_generic)
}

/**
 * 每一下一張小卡（報告的 reps[]）：大數字是幾項要改，緊跟著小字「項要改」（✓＝沒問題、?＝無法判斷、×＝沒計入），
 * 下面一行寫要改的規則名（下放太快）或沒計入的原因，不寫「Fix 1」。報告還沒到是等待色。點了影片跳到那一下。
 */
function repCards(session: Session, report: Report | null, reportState: string, t: T, lang: Lang): RepCard[] {
  const byRep = new Map(report?.reps.map((r) => [r.rep, r]))
  return session.reps.map((r) => {
    const rc = byRep.get(r.rep)
    if (!r.counted) return { n: r.rep, value: '×', segs: [], note: fill(t.note_rejected, { reason: rejectText(t, lang, r.reject_reason) }), dim: true }
    if (!rc) return { n: r.rep, value: '–', segs: ['wait'], note: reportState === 'missing' ? t.note_pending : t.note_unavailable }
    const segs = rc.checks.map((c) => OUTCOME[c.outcome])
    if (rc.status === 'ok') return { n: r.rep, value: '✓', segs, note: t.note_ok }
    if (rc.status === 'undecidable') return { n: r.rep, value: '?', segs, note: t.note_undecidable }
    const names = [...new Set(rc.checks.filter((c) => c.outcome === 'fix').map((c) => labelOf('rule', c.rule_id, lang, c.label)))]
    return { n: r.rep, value: rc.n_issues, unit: t.unit_fix, segs, note: names.join(lang === 'zh' ? '、' : ', ') }
  })
}

function RepChips({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { session, report, reportState, playhead } = ctx
  const total = session.reps.length
  return (
    <section data-testid="rep-strip">
      <SectionTitle
        right={
          <span data-testid="rep-position" className="tabular-nums">
            {playhead.rep === null ? fill(t.repNone, { total }) : fill(t.repPosition, { n: playhead.rep, total })}
          </span>
        }
      >
        {t.reps}
      </SectionTitle>
      <RepStrip reps={repCards(session, report, reportState, t, lang)} current={playhead.rep ?? undefined} onSelect={playhead.selectRep} />
    </section>
  )
}

/** ROY-782：主畫面改成逐下列表（rep_list.tsx），每下小卡搬進「進階」，放在檢查清單前面（點小卡換「這一下的檢查」）。 */
export default { id: 'rep_chips', order: 120, zone: 'details', Component: RepChips } satisfies PanelDef
