import type { z } from 'zod'
import type { Report as ReportSchema } from '@contracts/report'
import { pick, type Lang } from '@/lib/i18n'
import { cueFor } from './cues'
import { repScore, setScore, type ItemOutcome } from './score'
import strings from './summary.strings'
import { ZH } from './zh'

/**
 * 總結頁（ROY-782，12/13 Boss 定案）：分數、一段 3 句的總結、做得好和要改的點。
 * 全部由報告的結構化資料組（reps[].checks[] 的交叉查核、omitted、sections），不靠語言模型的句子：
 * 句子被查核擋掉時，要改的地方一樣講得到。語言模型的原句只放「進階」。
 * - 分數：score.ts（每一下滿分 100、錯一項扣 5 分，整組取平均；看不清楚的那一下不算）。哪一項算錯見 itemOutcome。
 * - 句子：cues.ts 的教練口吻（一條規則一句「要改時怎麼講」、一句「做到時怎麼誇」）；不寫秒數和角度。
 */
type Report = z.infer<typeof ReportSchema>
export type Check = Report['reps'][number]['checks'][number]

/** 總結會讀的報告欄位（測試只要給這些）。 */
export type SummaryReport = Pick<Report, 'exercise' | 'reps' | 'omitted' | 'sections' | 'claims'>

/**
 * 一項（這一下 × 這條規則）算不算錯（Q1 定案，和 ROY-781 即時頁同一條）：規則說錯，而且模型也說錯或模型沒有結果，才算錯、扣 5。
 * 讀檢查列的交叉查核（cross_check.status，正本是後端的 verifier/arbitration_table.json）：
 * - agree、no_model_result：照規則（有旗標＝錯、沒旗標＝對）；和後端寫的 outcome 一樣。
 * - disagree（reason_code 是 rule_model_disagree）：規則和模型意見不同，這一項算對、不扣分。
 *   後端的 outcome 是 undecidable（查核不讓 AI 講），只影響「進階」裡的查核結果，不影響分數和顏色。
 * - rule_only（模型沒把握）、not_visible（模型看不到）、model_only（規則量不到）：看不清楚，不扣分、也不算做對。
 * 規則量不到（rule.flagged 是 null）一律看不清楚。
 */
export function itemOutcome(c: Pick<Check, 'rule' | 'cross_check'>): ItemOutcome {
  if (c.rule.flagged === null) return 'unknown'
  switch (c.cross_check.status) {
    case 'agree':
    case 'no_model_result':
      return c.rule.flagged ? 'fix' : 'ok'
    case 'disagree':
      return 'ok'
    default:
      return 'unknown'
  }
}

const fill = (s: string, vars: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (m, k: string) => String(vars[k] ?? m))

// ---------------------------------------------------------------- 分數

/** 每一下查核後的結果：分數（看不清楚的那一下是 null）、做對／要改／看不清楚、要改的規則（照 itemOutcome）。 */
export type RepResult = { rep: number; score: number | null; status: 'ok' | 'fix' | 'unknown'; fixRules: string[] }

export function repResults(report: Pick<Report, 'reps'>): RepResult[] {
  return report.reps.map((r) => {
    const score = repScore(r.checks.map(itemOutcome))
    const fixRules = [...new Set(r.checks.filter((c) => itemOutcome(c) === 'fix').map((c) => c.rule_id))]
    const status = fixRules.length ? 'fix' : score === null ? 'unknown' : 'ok'
    return { rep: r.rep, score, status, fixRules }
  })
}

/** 整組的分數：每一下的平均（四捨五入）；每一下都看不清楚時是 null。 */
export const reportScore = (report: Pick<Report, 'reps'>) => setScore(repResults(report).map((r) => r.score))

// ---------------------------------------------------------------- 每條規則

/**
 * 一條規則在這組的結果（照 itemOutcome）：哪幾下做到（ok）、哪幾下要改（fix）、哪幾下看不清楚。checks 照下數排。
 * firm：做到的那幾下裡，規則和模型都說對（agree）或模型沒有結果（no_model_result）的；意見不同（disagree）不算。
 * 誇人只用 firm：意見不同的列在「進階」的 AI 教練欄是「判斷不了」，主畫面不能拿它來誇（reviewer 第 1 輪 P2-2）。
 */
export type RuleStat = { rule: string; ok: number[]; firm: number[]; fix: number[]; unknown: number[]; checks: Check[] }

/** 這一列能不能拿來誇：做到，而且不是規則和模型意見不同。 */
const firmOk = (c: Check) => itemOutcome(c) === 'ok' && (c.cross_check.status === 'agree' || c.cross_check.status === 'no_model_result')

/**
 * 每條規則做到幾下、要改幾下（照第一次出現的順序）。
 * 新手模式藏起來的（omitted）也算要改：omitted 的 check_ids 指到的就是規則和模型都說錯的檢查列，照列數就算到了；
 * 這裡不看 sections.to_fix（那是語言模型寫的句子，可能被查核擋掉）。
 */
export function ruleStats(report: Pick<Report, 'reps'>): RuleStat[] {
  const map = new Map<string, RuleStat>()
  for (const r of report.reps)
    for (const c of r.checks) {
      let s = map.get(c.rule_id)
      if (!s) map.set(c.rule_id, (s = { rule: c.rule_id, ok: [], firm: [], fix: [], unknown: [], checks: [] }))
      s.checks.push(c)
      const o = itemOutcome(c)
      ;(o === 'ok' ? s.ok : o === 'fix' ? s.fix : s.unknown).push(c.rep)
      if (firmOk(c)) s.firm.push(c.rep)
    }
  return [...map.values()]
}

// ---------------------------------------------------------------- 做得好、要改的點

export type PointKind = 'good' | 'fix'
/** 一點：哪條規則、哪幾下（做到或要改；做到只算 firm）、拿哪一下的哪一列來配關鍵幀。total＝這組查核過幾下。 */
export type Point = { kind: PointKind; rule: string; reps: number[]; total: number; check: Check }

/**
 * 要改的排序：要改的下數多的先 → 下一組的重點（focus_rule_id）→ 要改句子講的規則（to_fix）→ 新手模式藏起來的（omitted）→ 出現順序。
 * 做得好的排序：一下都沒錯的先 → 做到的下數多的先 → 出現順序；已經列在要改的規則不再當做得好。
 * 做得好只看 firm（規則和模型都說對、或模型沒有結果）：某條規則每一下都是意見不同時，不會被拿來誇。分數和顏色照 itemOutcome，不受影響。
 */
export function pickPoints(report: SummaryReport, max = 2): { good: Point[]; fix: Point[] } {
  const stats = ruleStats(report)
  const total = report.reps.length
  const okReps = new Set(repResults(report).filter((r) => r.status === 'ok').map((r) => r.rep))
  const claimRule = (id: string) => {
    const c = report.claims.find((x) => x.id === id)
    return c?.basis.rule?.rule_id ?? c?.rule_id ?? null
  }
  const preferred = [
    report.sections.next_set.focus_rule_id,
    ...report.sections.to_fix.map(claimRule),
    ...report.omitted.map((o) => o.rule_id),
  ].filter((x): x is string => x !== null)
  const rank = (rule: string) => {
    const i = preferred.indexOf(rule)
    return i < 0 ? preferred.length : i
  }
  const order = (s: RuleStat) => stats.indexOf(s)

  const fix = stats
    .filter((s) => s.fix.length > 0)
    .sort((a, b) => b.fix.length - a.fix.length || rank(a.rule) - rank(b.rule) || order(a) - order(b))
    .slice(0, max)
    .map((s): Point => ({ kind: 'fix', rule: s.rule, reps: s.fix, total, check: s.checks.find((c) => itemOutcome(c) === 'fix')! }))
  const fixed = new Set(fix.map((p) => p.rule))
  const good = stats
    .filter((s) => s.firm.length > 0 && !fixed.has(s.rule))
    .sort((a, b) => Number(a.fix.length > 0) - Number(b.fix.length > 0) || b.firm.length - a.firm.length || order(a) - order(b))
    .slice(0, max)
    .map((s): Point => {
      // 配圖挑「這一下全部做對」的那一下，沒有就挑這條做到的第一下（都只從 firm 的列挑）
      const oks = s.checks.filter(firmOk)
      return { kind: 'good', rule: s.rule, reps: s.firm, total, check: oks.find((c) => okReps.has(c.rep)) ?? oks[0]! }
    })
  return { good, fix }
}

// ---------------------------------------------------------------- 句子

/**
 * 一條規則的教練話（cues.ts）。表上沒有時退回：中文用規則的中文名包一句，英文用通用的一句；不露代號。
 */
export function cueText(exercise: string, rule: string, kind: PointKind, lang: Lang): string {
  const cue = cueFor(exercise, rule)
  if (cue) return cue[kind][lang]
  const t = pick(strings, lang)
  const rules: Record<string, string> = ZH.rule
  const name = lang === 'zh' && Object.hasOwn(rules, rule) ? rules[rule] : null
  if (kind === 'fix') return name ? fill(t.fixFallbackNamed, { name }) : t.fixFallback
  return name ? fill(t.goodFallbackNamed, { name }) : t.goodFallback
}

/** 休息時間講成「幾分鐘」（取到半分鐘），不寫秒數：145 秒 →「2 分半」、120 秒 →「2 分鐘」。 */
export function restText(sec: number, lang: Lang): string {
  const t = pick(strings, lang)
  const halves = Math.max(1, Math.round(sec / 30))
  const n = Math.floor(halves / 2)
  if (halves === 1) return t.min_half
  if (halves % 2 === 1) return fill(t.min_n_half, { n })
  return n === 1 ? t.min_one : fill(t.min_n, { n })
}

export type Summary = {
  score: number | null
  /** fix：有要改的；all_good：全部做對（第 2 句換成下一步可以挑戰的）；unseen：每一下都看不清楚 */
  mode: 'fix' | 'all_good' | 'unseen'
  good: Point | null
  fix: Point | null
  sentences: [string, string, string]
  text: string
}

/**
 * 總結那一段：固定 3 句，連成一段。
 * 1. 做得好：這組做到最多下的規則（pickPoints 的第一個 good），開頭照分數給一句（蠻標準、不錯、辛苦了）。
 * 2. 要改：要改最多下的規則（omitted 也算）。全部做對時改成「下一步可以挑戰的」；每一下都看不清楚時請他把手機放遠。
 * 3. 鼓勵＋下一組休息多久（報告的 rest_sec，講成幾分鐘）。
 */
export function buildSummary(report: SummaryReport, lang: Lang): Summary {
  const t = pick(strings, lang)
  const score = reportScore(report)
  // 和畫面上「做得好／要改」那幾點同一份（max 2）：總結誇的不會是下面列成要改的那條
  const { good: goods, fix: fixes } = pickPoints(report)
  const good = goods[0] ?? null
  const fix = fixes[0] ?? null
  const mode: Summary['mode'] = score === null ? 'unseen' : fix ? 'fix' : 'all_good'
  const ex = report.exercise
  const opener = score === null ? '' : score >= 90 ? t.open_great : score >= 75 ? t.open_good : t.open_effort

  const first = mode === 'unseen' ? t.unseen : good ? fill(t.good, { opener, cue: cueText(ex, good.rule, 'good', lang) }) : fill(t.goodNone, { opener })
  const fixCue = fix ? cueText(ex, fix.rule, 'fix', lang) : ''
  const second =
    mode === 'unseen'
      ? t.unseenFix
      : fix
        ? fill(t.fix, { cue: lang === 'en' ? fixCue.charAt(0).toLowerCase() + fixCue.slice(1) : fixCue })
        : t.challenge
  const rest = report.sections.next_set.rest_sec
  const third = rest === null ? t.restNone : fill(t.rest, { rest: restText(rest, lang) })
  const sentences: [string, string, string] = [first, second, third]
  return { score, mode, good, fix, sentences, text: sentences.join(lang === 'zh' ? '' : ' ') }
}
