import type { z } from 'zod'
import type { Report as ReportSchema, Section } from '@contracts/report'
import { pick, type Lang } from '@/lib/i18n'
import strings from './coach.strings'
import { labelOf } from './zh'

type Report = z.infer<typeof ReportSchema>
type Sentence = Report['claims'][number]
type SectionKey = z.infer<typeof Section>
type T = Record<keyof typeof strings.en, string>

/** AI 教練欄的一句；形狀和共用元件 CoachColumn 的 CoachLine 一樣。verdict 沒給＝不是查核過的句子（小提醒、休息）。 */
export type CoachLine = {
  key: string
  tone: 'fix' | 'ok' | 'info'
  tag: string
  text: string
  basis?: string
  verdict?: 'verified' | 'rewritten' | 'blocked'
}

const TONE: Record<SectionKey, CoachLine['tone']> = { to_fix: 'fix', overview: 'info', did_well: 'ok', next_set: 'info' }

const fill = (s: string, vars: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (m, k: string) => String(vars[k] ?? m))

/** 10 以上留一位小數，以下留兩位，去掉尾巴的 0。 */
const num = (v: number) => String(Number(v.toFixed(Math.abs(v) >= 10 ? 1 : 2)))

/** check_id 是 r<第幾下>:<rule_id>：數涵蓋幾下（同一下只算一次）。 */
const repCount = (checkIds: string[]) => new Set(checkIds.map((id) => id.slice(0, id.indexOf(':')))).size

/**
 * 檢查通過率的分子分母：每一下的每條規則是一項檢查（reps[].checks[]）。
 * ok＝通過、judged＝判得出的（ok＋要改）、unseen＝看不到（undecidable，不算進分母）。
 */
export function passCounts(report: Pick<Report, 'reps'>): { ok: number; judged: number; unseen: number } {
  let ok = 0
  let judged = 0
  let unseen = 0
  for (const c of report.reps.flatMap((r) => r.checks)) {
    if (c.outcome === 'undecidable') {
      unseen++
      continue
    }
    judged++
    if (c.outcome === 'ok') ok++
  }
  return { ok, judged, unseen }
}

/** 檢查通過率：判得出的檢查（outcome 是 ok 或 fix）裡 ok 的比例；一條都判不出時是 null（畫面顯示「—」）。 */
export function passRate(report: Pick<Report, 'reps'>): number | null {
  const { ok, judged } = passCounts(report)
  return judged ? ok / judged : null
}

/** 每一下查核後的結果（報告 reps[]，只有計入的下）：小卡用。names 是要改的規則名（同一下不重複）。 */
export type RepVerdict = { n: number; status: 'ok' | 'fix' | 'undecidable'; issues: number; names: string[]; segs: ('ok' | 'fix' | 'unknown')[] }

export function repVerdicts(report: Pick<Report, 'reps'>, lang: Lang): RepVerdict[] {
  const seg = { ok: 'ok', fix: 'fix', undecidable: 'unknown' } as const
  return report.reps.map((r) => ({
    n: r.rep,
    status: r.status,
    issues: r.n_issues,
    names: [...new Set(r.checks.filter((c) => c.outcome === 'fix').map((c) => labelOf('rule', c.rule_id, lang, c.label)))],
    segs: r.checks.map((c) => seg[c.outcome]),
  }))
}

/**
 * 把一份報告整理成 AI 教練欄的句子，順序固定：
 * 要改（sections.to_fix）→ 小提醒（omitted）→ 這組（overview）→ 做得好（did_well）→ 下一組（next_set＋休息秒數）。
 * - 查核狀態：verified、rewritten 照用；undecidable 和被移到 removed 的句子是 blocked（畫面劃掉），移到同一段最後。
 * - 小提醒：檢查清單標了要改、但沒寫進「要改」的規則（新手模式不列、或名額滿了），判斷規則不動，只改顯示；
 *   名額滿了的排在前面（和 #80「其他也要改的」「其他小問題」同一個分法）。
 *   下數寫「計入 N 下裡有幾下」，和這組的計入下數（overview.reps_counted）同一個分母；每一下都有才寫「N 下都有」
 *   （PM 第 3 輪：計入 12 下、10 下有，舊寫法「10 下都有」讀起來像這組只有 10 下）。
 * - 依據一行：規則量到的值和門檻（暫定門檻標「暫定」）、決策模型的選項；沒查核過的句子先寫原因。
 */
export function coachLines(report: Report, lang: Lang): CoachLine[] {
  const t: T = pick(strings, lang)
  const rows = report.reps.flatMap((r) => r.checks)
  const byId = new Map(report.claims.map((c) => [c.id, c]))
  const s = report.sections
  const ruleName = (id: string) => labelOf('rule', id, lang, rows.find((c) => c.rule_id === id)?.label)

  const sentenceLine = (c: Sentence, key: SectionKey, blocked: boolean): CoachLine => {
    const basis = basisOf(c, report, rows, lang, t)
    const verdict = blocked || c.verifier.status === 'undecidable' ? 'blocked' : c.verifier.status
    return { key: c.id, tone: TONE[key], tag: t[`tag_${key}`], text: c.text, ...(basis ? { basis } : {}), verdict }
  }
  /** 一段：sections 指到的句子、這段額外的行（休息）、這段被移到 removed 的句子；被攔下的（blocked）移到這段最後。 */
  const section = (key: SectionKey, ids: (string | null)[], extra: CoachLine[] = []): CoachLine[] => {
    const lines = [
      ...ids.flatMap((id) => {
        const c = id === null ? undefined : byId.get(id)
        return c ? [sentenceLine(c, key, false)] : []
      }),
      ...extra,
      ...report.removed.filter((c) => c.section === key).map((c) => sentenceLine(c, key, true)),
    ]
    return [...lines.filter((l) => l.verdict !== 'blocked'), ...lines.filter((l) => l.verdict === 'blocked')]
  }

  const omitReason = (code: string) =>
    code === 'below_min_severity'
      ? fill(t.omit_below_min_severity, { level: labelOf('level', report.policy.level, lang) })
      : code === 'over_quota'
        ? fill(t.omit_over_quota, { max: report.policy.max_to_fix })
        : fill(t.omit_generic, { code })
  const minor = (o: Report['omitted'][number]) => o.reason === 'below_min_severity'
  const omittedText = (o: Report['omitted'][number]) => {
    const n = repCount(o.check_ids)
    const total = Math.max(s.overview.reps_counted, n)
    return fill(n === total ? t.omittedTextAll : t.omittedText, { rule: ruleName(o.rule_id), n, total })
  }
  const omitted: CoachLine[] = [...report.omitted.filter((o) => !minor(o)), ...report.omitted.filter(minor)].map((o, i) => ({
    key: `omitted:${o.rule_id}:${i}`,
    tone: 'fix',
    tag: t.tag_omitted,
    text: omittedText(o),
    basis: omitReason(o.reason),
  }))

  // 休息秒數由程式填、不經查核：自己一行（沒有 verdict），依據是 rest_basis；沒有下一組句子時也照樣列。
  // rest_sec 是 null 時合約用 rest_basis 寫為什麼沒有建議：照樣出一行「沒有休息建議」（同 #80 的 advice.tsx）
  const { rest_sec: rest, rest_basis: restBasis } = s.next_set
  const restLine: CoachLine[] = [
    {
      key: 'next_set:rest',
      tone: 'info',
      tag: t.tag_next_set,
      text: rest === null ? t.restNone : fill(t.rest, { sec: rest }),
      ...(restBasis ? { basis: restBasis } : {}),
    },
  ]

  return [
    ...section('to_fix', s.to_fix),
    ...omitted,
    ...section('overview', [s.overview.sentence_id]),
    ...section('did_well', [s.did_well]),
    ...section('next_set', [s.next_set.sentence_id], restLine),
  ]
}

/** 一行依據：沒查核過的原因 · 規則量到的值和門檻 · 決策模型的選項 · 計次。什麼都沒有時是 undefined。 */
function basisOf(c: Sentence, report: Report, rows: Report['reps'][number]['checks'], lang: Lang, t: T): string | undefined {
  const parts: string[] = []
  const code = c.verifier.reason_code
  if (c.verifier.status !== 'verified' && code) parts.push(labelOf('reason', code, lang))
  const r = c.basis.rule
  if (r) {
    // 規則根據沒寫單位：拿同一個特徵的檢查列的單位；找不到列時照特徵名的結尾（_deg、_sec）
    const unit = rows.find((x) => x.rule.feature === r.feature)?.rule.unit ?? r.feature.match(/_(deg|sec)$/)?.[1]
    const u = unit && Object.hasOwn(t, `unit_${unit}`) ? t[`unit_${unit}` as keyof T] : ''
    const vars = { feature: labelOf('metric', r.feature, lang), op: r.op, threshold: num(r.threshold) + u }
    let line = r.value === null ? fill(t.basisRuleNoValue, vars) : fill(t.basisRule, { ...vars, value: num(r.value) + u })
    if (r.triggered_by?.startsWith('or:')) line += fill(t.basisOr, { feature: labelOf('metric', r.triggered_by.slice(3), lang) })
    if (r.value_status === 'proposed') line += t.provisional
    parts.push(line)
  }
  const m = c.basis.model
  if (m) {
    const choice = typeof m.choice === 'number' ? num(m.choice) : labelOf('choice', m.choice, lang)
    const p = typeof m.choice === 'string' ? m.probabilities[m.choice] : undefined
    parts.push(p === undefined ? fill(t.basisModelNoP, { choice }) : fill(t.basisModel, { choice, p: num(p), threshold: num(m.threshold) }))
  }
  if (c.basis.kind === 'count') {
    const o = report.sections.overview
    parts.push(fill(t.basisCount, { counted: o.reps_counted, rejected: o.reps_rejected }))
  }
  return parts.length ? parts.join(t.sep) : undefined
}
