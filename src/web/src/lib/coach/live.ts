/**
 * 即時頁「教練一次只講一句」（ROY-781）：每結算一下，挑出這一下要講的那一句（純函式，不碰 React）。
 * - 做對（判得出的規則都通過）：一句簡短的稱讚，幾句輪流用；另外給一個英文稱讚詞（語音用，cues.ts 的 praiseFor），
 *   連續做對越多下越強。
 * - 做錯：只講最重要的那一條（照動作設定裡規則的順序，exercises.ts）。每一下做錯都講（ROY-796，Boss 12/14：
 *   以前第一次做錯只講一句「怎麼改」，看不出錯在哪），句子用 cues.ts 的 live 句「錯在哪＋怎麼改」，不寫秒數和角度
 *   （數據畫在小卡的速度條上）；對照表查不到時退回規則的中文名，不露出代號。
 * - 同一條規則連續錯 2 下：換成一句長一點的建議（longAdvice，固定句型組的，不讓 AI 現寫）。一組最多 3 句長句，同一條規則講過就不再講。
 *   長句本身就是「要改時怎麼講＋你連兩下都怎麼了＋下一下怎麼做」，一樣講得出錯在哪，所以保留（ROY-796 決定）。
 * - 每條都看不到：「這下看不清楚」。
 * - 整組趨勢（ROY-796 第 2 個 PR，C，`./insights`）：做對的那一下，最近 3 下有趨勢（越做越快、開始借力、幅度越來越小、
 *   左右不平均）就講趨勢句（cues.ts 的固定模板，新手用溫和版本）代替稱讚；每種趨勢一組講一次。做錯照舊優先講錯在哪。
 * - 有傷病（Profile）：這組第一次糾正或講趨勢時，句子後面加「不舒服就停」（只顯示，語音照原句）。
 * 「連續」照下數算：中間有一下這條規則看不到（unknown）或通過，就重新算。
 * 一組做完、查核回來後的一句總結是 `setSummary`；語音念不寫數字的版本（`setSummaryVoice`）。
 */
import type { z } from 'zod'
import type { Report as ReportSchema } from '@contracts/report'
import { pick, type Lang } from '@/lib/i18n'
import { EXERCISES } from '@/lib/live/exercises'
import liveStrings from '@/lib/live/strings'
import type { CheckId, CheckResult, ExerciseId, Outcome, Rep } from '@/lib/live/types'
import { CARE_TAIL, cueFor, praiseFor, type PraiseWord } from './cues'
import { SET_OK_KEY, setClipKey } from './cueVoice'
import { DEFAULT_PROFILE, repStats, trendLine, trendOf, trendVoice, type CoachProfile, type RepStats, type TrendKind } from './insights'
import strings from './live.strings'
import { labelOf } from './zh'

type T = Record<keyof typeof strings.en, string>
type Report = z.infer<typeof ReportSchema>

/** 一組最多幾句長句 */
export const MAX_LONG_PER_SET = 3
/** 同一條規則連續錯幾下才講長句 */
export const LONG_AFTER = 2
/** 稱讚輪流用的句數（live.strings 的 praise_0..） */
const PRAISE_COUNT = 6

const fill = (s: string, vars: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (m, k: string) => String(vars[k] ?? m))

/** 一下的顏色：至少一條要改＝fix（紅）；沒有要改、至少一條通過＝ok（綠）；每條都看不到＝unseen（灰）。 */
export type RepTone = 'ok' | 'fix' | 'unseen'
export function repTone(rep: Pick<Rep, 'checks'>): RepTone {
  if (rep.checks.some((c) => c.outcome === 'fix')) return 'fix'
  return rep.checks.some((c) => c.outcome === 'ok') ? 'ok' : 'unseen'
}

/** 這一下教練講的那一句。 */
export type CoachSay = {
  /** 第幾下（這組從 1 開始） */
  n: number
  tone: RepTone
  kind: 'praise' | 'fix' | 'long' | 'unseen' | 'trend'
  text: string
  /** fix、long：講的是哪一條規則 */
  rule?: CheckId
  /** 連續做對幾下（做錯歸零；看不清楚的那下不算、也不歸零） */
  streak: number
  /** 做對：要念的英文稱讚詞（trend 也有：中央次數下面照樣寫；語音念趨勢句，檔不在才念稱讚詞） */
  praise?: PraiseWord
  /** trend：哪一種趨勢（ROY-796 C） */
  trend?: TrendKind
  /** trend：要念的語音（public/audio/cue/<lang>/ 底下的名字，cueVoice.ts） */
  voice?: string
}

/**
 * 決策模型對這一下每一項的看法（第 2 階段才有：每一下即時經 MCP 問 judge_ask_live_rep）。
 * 第 5 輪定案：每一項兩邊都說要改才算要改；只有一邊說錯維持綠色、不扣分、Coach G 不搖頭；模型沒回照規則。
 * 第 1 階段還沒有模型結果：useRepFeed 的 RepEvent.model 一律是 null，這裡的 createRepCoach、`./score` 都吃 `{ checks }`，
 * 第 2 階段把合併後的 checks 餵進來就好，呼叫的形狀不用改。
 */
export type ModelRep = Partial<Record<CheckId, Outcome>>

/** 產生長句要用的資料：哪一條規則、連續錯的那幾下（照下數排，最後一下是這一下）。 */
export type LongAdviceInput = { exercise: ExerciseId; check: CheckId; reps: { n: number; check: CheckResult }[]; lang: Lang }
/** 產生長句的函式：預設用固定句型（templateLongAdvice），之後換成 LLM 時換掉這個。 */
export type LongAdvice = (input: LongAdviceInput) => string

/** 長句開頭的那一句：cues.ts 的「要改時怎麼講」；查不到退回規則的中文名（`@/lib/live/strings` 的 check_*）。 */
export function fixLine(exercise: ExerciseId, check: CheckId, lang: Lang): string {
  return cueFor(exercise, check)?.fix[lang] ?? pick(liveStrings, lang)[`check_${check}`]
}

/** 做錯那一下的那一句（ROY-796）：cues.ts 的 live 句，「錯在哪＋怎麼改」；查不到一樣退回規則名。 */
export function liveLine(exercise: ExerciseId, check: CheckId, lang: Lang): string {
  return cueFor(exercise, check)?.live[lang] ?? pick(liveStrings, lang)[`check_${check}`]
}

/** 預設的長句：教練那一句＋「你連兩下都…」＋下一下怎麼做，用固定句型組；不寫數字。 */
export const templateLongAdvice: LongAdvice = ({ exercise, check, lang }) => {
  const t = pick(strings, lang)
  return fill(t.long, { fix: fixLine(exercise, check, lang), miss: t[`miss_${check}`], next: t[`next_${check}`] })
}

/** profile：教練參考的 Profile（ROY-796 C），每一下讀一次（頁面讀到背景之後才有，不用重建教練）；不給＝新手、無傷病。 */
export type RepCoachOptions = { exercise: ExerciseId; lang: Lang; longAdvice?: LongAdvice; profile?: () => CoachProfile }

/** 教練吃的一下：檢查（套上模型看法的）一定要有；時間、幅度、左右（趨勢用）規則引擎給的才有。 */
export type CoachRep = Pick<Rep, 'checks'> & Partial<Pick<Rep, 'start' | 'top' | 'end' | 'rom' | 'sym'>>

/**
 * 一組的教練：照順序餵每一下（next），回這一下要講的一句。換下一組呼叫 reset。
 * 內部只記：每條規則連續錯到第幾下、這組講過長句的規則、長句數、連續做對幾下、稱讚輪到哪一句、
 * 每一下的數據（趨勢）、講過的趨勢、有沒有提醒過「不舒服就停」。
 */
export function createRepCoach({ exercise, lang, longAdvice = templateLongAdvice, profile = () => DEFAULT_PROFILE }: RepCoachOptions) {
  const t = pick(strings, lang)
  const order = EXERCISES[exercise].checks.map((c) => c.id)
  const rank = (id: CheckId) => {
    const i = order.indexOf(id)
    return i < 0 ? order.length : i
  }
  let runs = new Map<CheckId, { n: number; check: CheckResult }[]>()
  let spoken = new Set<CheckId>()
  let longCount = 0
  let streak = 0
  let praiseAt = 0
  let history: RepStats[] = []
  let trends = new Set<TrendKind>()
  let cared = false
  /** 有傷病：這組第一次糾正或講趨勢加「不舒服就停」 */
  const care = (text: string, who: CoachProfile) => {
    if (!who.injured || cared) return text
    cared = true
    return CARE_TAIL[lang].replace('{text}', text.replace(/[。.]$/, ''))
  }

  return {
    next(rep: CoachRep, n: number): CoachSay {
      const tone = repTone(rep)
      const who = profile()
      history.push(repStats(exercise, { start: 0, top: 0, end: 0, ...rep }))
      // 連續錯：這下要改的接上去，通過或看不到的斷掉
      const next = new Map<CheckId, { n: number; check: CheckResult }[]>()
      for (const c of rep.checks) if (c.outcome === 'fix') next.set(c.id, [...(runs.get(c.id) ?? []), { n, check: c }])
      runs = next

      if (tone === 'unseen') return { n, tone, kind: 'unseen', text: t.unseen, streak }
      if (tone === 'ok') {
        streak++
        const praise = praiseFor(streak) ?? 'Good'
        const trend = trendOf(exercise, history)
        if (trend && !trends.has(trend)) {
          trends.add(trend)
          return { n, tone, kind: 'trend', trend, text: care(trendLine(exercise, trend, who, lang), who), streak, praise, voice: trendVoice(exercise, trend, who) }
        }
        const text = t[`praise_${praiseAt++ % PRAISE_COUNT}` as keyof T]
        return { n, tone, kind: 'praise', text, streak, praise }
      }
      streak = 0
      const fixes = rep.checks.filter((c) => c.outcome === 'fix').sort((x, y) => rank(x.id) - rank(y.id))
      const due = longCount < MAX_LONG_PER_SET ? fixes.find((c) => !spoken.has(c.id) && (runs.get(c.id)?.length ?? 0) >= LONG_AFTER) : undefined
      if (due) {
        spoken.add(due.id)
        longCount++
        return { n, tone, kind: 'long', rule: due.id, streak, text: care(longAdvice({ exercise, check: due.id, reps: runs.get(due.id)!, lang }), who) }
      }
      const first = fixes[0]
      return { n, tone, kind: 'fix', rule: first.id, streak, text: care(liveLine(exercise, first.id, lang), who) }
    },
    reset() {
      runs = new Map()
      spoken = new Set()
      longCount = 0
      streak = 0
      praiseAt = 0
      history = []
      trends = new Set()
      cared = false
    },
  }
}

export type RepCoach = ReturnType<typeof createRepCoach>

/**
 * 小卡的速度條：這一下的下放（深蹲是下蹲）秒數對門檻。不顯示數字，只給比例和快慢。
 * ratio＝秒數 ÷ 門檻（1＝剛好在門檻），fast＝比門檻快（要改）。這一下量不到或這個動作沒有這條規則時是 null。
 */
export function tempoOf(rep: Pick<Rep, 'checks'>): { ratio: number; fast: boolean } | null {
  const c = rep.checks.find((x) => x.metric === 'eccentric_sec')
  if (!c || c.value == null || c.limit <= 0) return null
  return { ratio: c.value / c.limit, fast: c.outcome === 'fix' }
}

/**
 * 查核回來後即時頁的一句總結：「計入 10 下，下放太快 10 下都有」。
 * 講「要改」最多下的那條規則（同一下同一條只算一次；一樣多時取報告裡先出現的）；沒有要改的就說每一下都過關。
 * 完整清單只在報告頁。
 */
export function setSummary(report: Pick<Report, 'reps' | 'sections'>, lang: Lang): string {
  const t = pick(strings, lang)
  const n = report.sections.overview.reps_counted
  if (n === 0) return t.sumEmpty
  const top = topFix(report)
  if (!top) return fill(t.sumNone, { n })
  const rule = labelOf('rule', top.id, lang, top.label)
  return fill(top.k >= n ? t.sumAll : t.sumSome, { n, k: top.k, rule })
}

/** 要改最多下的那條規則（同一下同一條只算一次；一樣多時取報告裡先出現的）；沒有要改的是 null。 */
function topFix(report: Pick<Report, 'reps'>): { id: string; k: number; label: string | null | undefined } | null {
  const tally = new Map<string, { reps: Set<number>; label: string | null | undefined }>()
  for (const r of report.reps)
    for (const c of r.checks) {
      if (c.outcome !== 'fix') continue
      const row = tally.get(c.rule_id) ?? { reps: new Set<number>(), label: c.label }
      row.reps.add(r.rep)
      tally.set(c.rule_id, row)
    }
  let top: { id: string; k: number; label: string | null | undefined } | null = null
  for (const [id, row] of tally) if (!top || row.reps.size > top.k) top = { id, k: row.reps.size, label: row.label }
  return top
}

/**
 * 整組總結的語音（ROY-796 C，語音第 2 批）：泡泡那句有數字，語音念不寫數字的版本（cueVoice.ts 的名字）。
 * 有要改的：`<動作>.set.<那條規則>`（錄了後端規則的；前端沒有的規則沒有檔、不出聲）；都過關：`set.ok`；沒有計入：null。
 */
export function setSummaryVoice(report: Pick<Report, 'reps' | 'sections'>, exercise: ExerciseId): string | null {
  if (report.sections.overview.reps_counted === 0) return null
  const top = topFix(report)
  return top ? setClipKey(exercise, top.id) : SET_OK_KEY
}
