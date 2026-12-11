import { Section } from '@contracts/report'
import { useStrings } from '@/lib/i18n'
import { Expand, focusCheck, reasonText } from '../CheckRow'
import type { Sentence } from '../check-sections'
import { StatusBadge, type BadgeKind } from '../StatusBadge'
import type { Report } from '../useAnalysisData'
import strings from './advice.strings'
import checklistStrings from './checklist.strings'
import type { PanelDef, PanelProps } from './index'
import { fill } from './top.strings'

type SectionKey = (typeof Section.options)[number]

/** 每段有哪幾句：照報告 sections 指到的句子 id（四段的順序就是 sections 的順序）。 */
export function sentenceIds(sections: Report['sections'], key: SectionKey): string[] {
  switch (key) {
    case 'overview':
      return [sections.overview.sentence_id]
    case 'to_fix':
      return sections.to_fix
    case 'did_well':
      return sections.did_well ? [sections.did_well] : []
    case 'next_set':
      return sections.next_set.sentence_id ? [sections.next_set.sentence_id] : []
  }
}

/**
 * 這句話憑什麼說：
 * - checks：連到檢查清單的列（check_ids）。
 * - other：概況、做得好的、下一組這三段可以不連到列，改列它的根據（次數統計、哪幾下、哪條規則、模型）。
 * - missing：缺根據。「要改的」沒連到任何一列；或其他段連一個根據都沒有。畫面標警示，不當成正常句子。
 */
export type Grounding =
  | { kind: 'checks'; checkIds: string[] }
  | { kind: 'other'; count: boolean; reps: number[]; ruleId: string | null; model: boolean }
  | { kind: 'missing' }

export function groundingOf(s: Sentence): Grounding {
  if (s.check_ids.length > 0) return { kind: 'checks', checkIds: s.check_ids }
  // 要改的一定是針對這組某幾下的檢查結果；沒連到任何一列就是缺根據
  if (s.section === 'to_fix') return { kind: 'missing' }
  const reps = [...new Set(s.evidence.map((e) => e.rep))].sort((a, b) => a - b)
  const ruleId = s.basis.rule?.rule_id ?? null
  const count = s.basis.kind === 'count'
  const model = s.basis.model !== null
  if (!count && !reps.length && !ruleId && !model) return { kind: 'missing' }
  return { kind: 'other', count, reps, ruleId, model }
}

const chip =
  'inline-flex min-h-8 items-center rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-bg) px-(--gc-space-2) font-mono text-(length:--gc-text-xs) text-(--gc-accent) underline-offset-2 hover:underline'

/** 規則 id → 檢查清單上的名稱（同一份報告只建一次）；沒有那條規則的列就顯示 id。 */
const labelCache = new WeakMap<Report, Map<string, string>>()
function ruleLabelIn(report: Report, id: string): string {
  let labels = labelCache.get(report)
  if (!labels) {
    labels = new Map()
    for (const c of report.reps.flatMap((r) => r.checks)) if (!labels.has(c.rule_id)) labels.set(c.rule_id, c.label)
    labelCache.set(report, labels)
  }
  return labels.get(id) ?? id
}

/** 點了連到檢查清單的那一列：切到那一下、捲過去並標亮。 */
function goCheck(ctx: PanelProps['ctx'], id: string) {
  const c = ctx.report!.reps.flatMap((r) => r.checks).find((x) => x.check_id === id)
  if (!c) return
  ctx.playhead.selectRep(c.rep)
  focusCheck(id)
}

function SentenceItem({ s, ctx }: { s: Sentence; ctx: PanelProps['ctx'] }) {
  const t = useStrings(strings)
  const ct = useStrings(checklistStrings)
  const report = ctx.report!
  const g = groundingOf(s)
  const badge: BadgeKind = g.kind === 'missing' ? 'no_basis' : s.verifier.status
  const reason = s.verifier.status === 'verified' ? null : reasonText(ct, s.verifier.reason_code)
  const ruleLabel = (id: string) => ruleLabelIn(report, id)
  return (
    <li
      data-sentence={s.id}
      data-sentence-status={badge}
      className={`flex flex-col gap-(--gc-space-1) py-(--gc-space-2) ${badge === 'no_basis' ? 'rounded-(--gc-radius) border border-dashed border-(--gc-status-fix) px-(--gc-space-2) text-(--gc-muted)' : ''}`}
    >
      <div className="flex items-start gap-(--gc-space-2)">
        <StatusBadge kind={badge} />
        <p data-sentence-text className={`min-w-0 ${badge === 'no_basis' ? 'line-through decoration-(--gc-status-fix)/40' : ''}`}>
          {s.text}
        </p>
      </div>
      {g.kind === 'missing' && (
        <p data-missing-basis className="text-(length:--gc-text-xs) font-medium text-(--gc-status-fix)">
          {t.noBasis}
        </p>
      )}
      {reason && (
        <p data-sentence-reason className="text-(length:--gc-text-xs) text-(--gc-muted)">
          {reason}
        </p>
      )}
      <div data-basis={g.kind} className="flex flex-wrap items-center gap-(--gc-space-1) text-(length:--gc-text-xs) text-(--gc-muted)">
        {g.kind !== 'missing' && <span>{t.basis}:</span>}
        {g.kind === 'checks' &&
          g.checkIds.map((id) => (
            <button key={id} type="button" data-check-link={id} onClick={() => goCheck(ctx, id)} className={chip}>
              {id}
            </button>
          ))}
        {g.kind === 'other' && (
          <>
            {g.count && <span data-basis-count>{t.basis_count}</span>}
            {!g.count && g.reps.length > 0 && <span>{t.basis_reps}</span>}
            {g.reps.map((n) => (
              <button key={n} type="button" data-rep-link={n} onClick={() => ctx.playhead.selectRep(n)} className={chip}>
                #{n}
              </button>
            ))}
            {g.ruleId && (
              <span data-basis-rule={g.ruleId}>
                {t.basis_rule} {ruleLabel(g.ruleId)}
              </span>
            )}
          </>
        )}
      </div>
      <Expand props={{ target: 'sentence', sentence: s, report }} />
    </li>
  )
}

type Omitted = Report['omitted'][number]

/** 嚴重度低於這個程度設的最低嚴重度（才是「小問題」）；超過要改的上限的不是小問題，只是名額滿了。 */
const isMinor = (o: Omitted) => o.reason === 'below_min_severity'

/**
 * 檢查清單標了要改、但沒寫進「要改的」那幾條（報告的 omitted），分兩組：
 * - minor：程度設的最低嚴重度以下 →「其他小問題」；
 * - more：超過要改的上限（或不認得的原因）→「其他也要改的」。
 * 不是 AI 說出口的句子，所以沒有查核標記；每條連到它在檢查清單的列，讓清單和建議對得起來。
 */
function OmittedList({ ctx, kind, items }: { ctx: PanelProps['ctx']; kind: 'minor' | 'more'; items: Omitted[] }) {
  const t = useStrings(strings)
  const ct = useStrings(checklistStrings)
  const report = ctx.report!
  const reasonOf = (code: string) => {
    const key = `omitted_${code}`
    return key in t ? t[key as keyof typeof t] : fill(ct.reason_generic, { code })
  }
  if (!items.length) return null
  return (
    <div data-omitted={kind} className="mt-(--gc-space-2) flex flex-col">
      <h4 className="text-(length:--gc-text-xs) font-semibold text-(--gc-muted)">{kind === 'minor' ? t.omittedMinor : t.omittedMore}</h4>
      <ul className="flex flex-col divide-y divide-(--gc-border)">
        {items.map((o, i) => (
          <li key={`${o.rule_id}-${i}`} data-omitted-rule={o.rule_id} className="flex flex-col gap-(--gc-space-1) py-(--gc-space-2)">
            <p className="font-medium">{ruleLabelIn(report, o.rule_id)}</p>
            <p data-omitted-reason className="text-(length:--gc-text-xs) text-(--gc-muted)">
              {reasonOf(o.reason)}
            </p>
            {o.check_ids.length > 0 && (
              <div className="flex flex-wrap items-center gap-(--gc-space-1) text-(length:--gc-text-xs) text-(--gc-muted)">
                <span>{t.basis}:</span>
                {o.check_ids.map((id) => (
                  <button key={id} type="button" data-omitted-link={id} onClick={() => goCheck(ctx, id)} className={chip}>
                    {id}
                  </button>
                ))}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

const EMPTY: Record<SectionKey, keyof typeof strings.en | null> = {
  overview: null,
  to_fix: 'emptyToFix',
  did_well: 'emptyDidWell',
  next_set: 'emptyNextSet',
}

/**
 * AI 建議：固定四段（這組概況、要改的、做得好的、下一組＋休息秒數），照報告的 sections 排。
 * 每句旁邊是查核標記與連到檢查清單的小標籤；休息秒數直接顯示程式填的 rest_sec。不給總分。
 * 「要改的」下面另列沒寫進建議的項目（omitted）。這時要改的是空的也不說「沒有要改的」：
 * 都是小問題就說「沒有大問題要改」；有名額滿了沒寫進去的，就不放空白說明，直接列出來。
 */
function Advice({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const report = ctx.report
  if (!report) return null
  const byId = new Map(report.claims.map((c) => [c.id, c]))
  const next = report.sections.next_set
  return (
    <div data-testid="advice" className="flex flex-col gap-(--gc-space-3)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">{t.title}</h2>
      {Section.options.map((key) => {
        const sentences = sentenceIds(report.sections, key).flatMap((id) => byId.get(id) ?? [])
        const omitted = key === 'to_fix' ? report.omitted : []
        const minor = omitted.filter(isMinor)
        const more = omitted.filter((o) => !isMinor(o))
        const empty = more.length ? null : minor.length ? 'emptyToFixMajor' : EMPTY[key]
        return (
          <section key={key} data-advice-section={key} className="flex flex-col">
            <h3 className="text-(length:--gc-text-xs) font-semibold text-(--gc-muted)">{t[`section_${key}`]}</h3>
            {sentences.length > 0 ? (
              <ul className="flex flex-col divide-y divide-(--gc-border)">
                {sentences.map((s) => (
                  <SentenceItem key={s.id} s={s} ctx={ctx} />
                ))}
              </ul>
            ) : (
              empty && <p className="py-(--gc-space-1) text-(length:--gc-text-sm) text-(--gc-muted)">{t[empty]}</p>
            )}
            <OmittedList ctx={ctx} kind="more" items={more} />
            <OmittedList ctx={ctx} kind="minor" items={minor} />
            {key === 'next_set' && (
              <p data-rest className="mt-(--gc-space-1) flex flex-col text-(length:--gc-text-sm)">
                <span data-rest-sec={next.rest_sec ?? ''} className="font-semibold tabular-nums">
                  {next.rest_sec !== null ? fill(t.rest, { sec: next.rest_sec }) : t.restNone}
                </span>
                <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{next.rest_basis}</span>
              </p>
            )}
          </section>
        )
      })}
    </div>
  )
}

export default { id: 'advice', order: 80, when: (ctx) => ctx.report !== null, Component: Advice } satisfies PanelDef
