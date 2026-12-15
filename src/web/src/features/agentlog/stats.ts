import type { z } from 'zod'
import type { McpCalls } from '@contracts/mcp_calls'

/**
 * Agent 流程紀錄頁的數字（ROY-787）：全部從 `GET /api/jobs/{job_id}/mcp/calls` 算，畫面不寫死。
 * 驗收：流程圖每一格的次數加起來＝稽核裡這一組的列數；時間軸一列一次呼叫。
 */
export type Data = z.output<typeof McpCalls>
export type Call = Data['calls'][number]
export type JudgeCall = Data['judge'][number]
export type LlmCall = Data['llm'][number]

/** 流程圖主線（鏡頭／影片不經 MCP，不在這裡）與旁邊的共用查詢。 */
export const FLOW = ['vision', 'judge', 'coach', 'verifier'] as const
export const SIDE = ['profile', 'standards', 'session'] as const
type Box = (typeof FLOW)[number] | (typeof SIDE)[number]

export function median(xs: number[]): number {
  if (xs.length === 0) return 0
  const s = [...xs].sort((a, b) => a - b)
  const m = Math.floor(s.length / 2)
  return s.length % 2 ? s[m]! : (s[m - 1]! + s[m]!) / 2
}

/** 平均（票：每一格寫經 MCP 呼叫幾次、平均花多久）；沒有呼叫是 0。 */
export function mean(xs: number[]): number {
  return xs.length === 0 ? 0 : xs.reduce((a, b) => a + b, 0) / xs.length
}

/** 每一格的次數；不在 7 格裡的 namespace（unknown、遠端掛的）記在 other，總數才對得上。 */
export function flowCounts(data: Data): Record<Box | 'other', number> {
  const out = Object.fromEntries([...FLOW, ...SIDE, 'other'].map((k) => [k, 0])) as Record<Box | 'other', number>
  for (const c of data.calls) {
    const key = (FLOW as readonly string[]).includes(c.namespace) || (SIDE as readonly string[]).includes(c.namespace)
    out[key ? (c.namespace as Box) : 'other'] += 1
  }
  return out
}

/** Judge 的列 → 同一下的決策模型呼叫（同一下問了不只一次時照順序配）。key 是 call.seq。 */
export function judgeFor(data: Data): Map<number, JudgeCall> {
  const byRep = new Map<number, JudgeCall[]>()
  for (const j of data.judge) byRep.set(j.rep, [...(byRep.get(j.rep) ?? []), j])
  const out = new Map<number, JudgeCall>()
  for (const c of data.calls) {
    if (c.namespace !== 'judge' || c.rep === null) continue
    const next = byRep.get(c.rep)?.shift()
    if (next) out.set(c.seq, next)
  }
  return out
}

/** 流程圖 Judge 格寫的模型：第一個有模型的紀錄。模型逾時、出錯那一下沒有模型（model 是 null，ROY-795）；都沒有是 null。 */
export const judgeModel = (data: Data): string | null => data.judge.find((j) => j.model !== null)?.model ?? null

/** 這一下問了模型、但沒拿到回應（逾時、出錯、回應不是物件）：寫入端記 model＝null，每題沒有選項、機率。
 * 畫面不能寫「這個視角不問」或「N 題答案」（ROY-795）。整下都不適用這個視角（view_not_supported）、動作沒有題庫
 * （no_questions）也是 model＝null，但那是真的沒問，不算。 */
export const noReply = (j: JudgeCall): boolean => j.model === null && j.outcome !== 'ok' && !notAsked(j)

/** 這一下沒有適合這個視角的題，寫入端沒問模型（outcome view_not_supported）：照設計跳過，不算失敗（ROY-798）。 */
export const viewNotAsked = (j: JudgeCall): boolean => j.outcome === 'view_not_supported'

/** 這個動作沒有決策模型的題庫（徒手三個動作），寫入端沒問模型（outcome no_questions，question_ids 空的，ROY-785 PR5a）：
 * 照設計跳過，不算失敗，和 view_not_supported 一樣（ROY-785 PR5b）。 */
export const noQuestionBank = (j: JudgeCall): boolean => j.outcome === 'no_questions'

/** 照設計沒問模型（這個視角不問、這個動作沒有題庫）：中性色，不算失敗。 */
export const notAsked = (j: JudgeCall): boolean => viewNotAsked(j) || noQuestionBank(j)

export type Answer = JudgeCall['answers'][number]
/** 每題卡片寫哪一種（ROY-798）：有問有答（有機率）、問了沒回（整下沒拿到模型回應）、有問但沒有機率
 * （模型有回，例：not_visible、這題回得不合格）、這個視角不問。 */
export type AnswerState = 'answered' | 'no_reply' | 'no_answer' | 'not_asked'

/** 有問沒問看寫入端記的 question_ids（這一下實際問模型的題）。舊紀錄沒有這欄時照原本的寫法推：
 * 沒拿到模型回應那一下當題都問了，其他沒有機率的當這個視角不問。 */
export function answerState(j: JudgeCall, a: Answer): AnswerState {
  const asked = j.question_ids ? j.question_ids.includes(a.question_id) : a.probability !== null || noReply(j)
  if (!asked) return 'not_asked'
  if (a.probability !== null) return 'answered'
  return noReply(j) ? 'no_reply' : 'no_answer'
}

/** 結果欄「N 題答案」的 N（ROY-807）：這一下實際問模型的題數，看寫入端記的 question_ids；這個視角不問的題不算。
 * 舊紀錄沒有這欄時照舊用 answers 的筆數。 */
export const answersCount = (j: JudgeCall): number => (j.question_ids ? j.question_ids.length : j.answers.length)

/** Coach 取提示詞的列（prompt、namespace coach）→ 接著的語言模型呼叫（role coach）。照順序一對一，多出來的
 * （例：失敗後改用備援，多一列）都掛在最後一個取提示詞的列。key 是 call.seq。 */
export function llmFor(data: Data): Map<number, LlmCall[]> {
  const prompts = data.calls.filter((c) => c.kind === 'prompt' && c.namespace === 'coach')
  const out = new Map<number, LlmCall[]>()
  if (prompts.length === 0) return out
  data.llm
    .filter((l) => l.role === 'coach')
    .forEach((l, i) => {
      const seq = prompts[Math.min(i, prompts.length - 1)]!.seq
      out.set(seq, [...(out.get(seq) ?? []), l])
    })
  return out
}

/** 語言模型這次算失敗：有錯誤，或改用了備援模型。 */
export const llmFailed = (l: LlmCall) => !l.ok || l.fallback_from !== null

/** 要標顏色的列：MCP 回錯；決策模型不是 ok（逾時、失敗、改用規則判斷；逾時那一下 model 是 null，ROY-795）；
 * 接著的語言模型失敗或改用備援。這個視角不問模型（view_not_supported，ROY-798）、動作沒有題庫（no_questions，ROY-785）不算。 */
export function isFailed(call: Call, judge?: JudgeCall, llms: LlmCall[] = []): boolean {
  return !call.ok || (judge !== undefined && judge.outcome !== 'ok' && !notAsked(judge)) || llms.some(llmFailed)
}

/** 這一組要標顏色的列（call.seq）：摘要的失敗數、每一格的失敗數、時間軸的顏色都用這一份。 */
export function failures(data: Data): Set<number> {
  const judges = judgeFor(data)
  const llms = llmFor(data)
  return new Set(data.calls.filter((c) => isFailed(c, judges.get(c.seq), llms.get(c.seq))).map((c) => c.seq))
}

export function nsStats(data: Data, ns: string) {
  const calls = data.calls.filter((c) => c.namespace === ns)
  const bad = failures(data)
  const ms = calls.map((c) => c.ms)
  return { n: calls.length, failed: calls.filter((c) => bad.has(c.seq)).length, mean: mean(ms), median: median(ms) }
}

/** 時間軸：一列一次呼叫，照開始時間排；同時開始的照稽核順序（結束先後）。算不出時間的排最後。
 * 即時那組（ROY-792）照 seq（稽核檔的順序＝結束的先後）排：它的 t_ms 是從只記到秒的稽核時間推的，下一下來得快時
 * 第 2 下的 Judge 會算得比第 1 下的 Verifier 早，照 t_ms 排順序就錯了；所以時間欄可能比上一列小（ROY-795）。 */
export function timeline(data: Data, bySeq = isLiveSet(data.job_id)): Call[] {
  if (bySeq) return [...data.calls].sort((a, b) => a.seq - b.seq)
  return [...data.calls].sort((a, b) => (a.t_ms ?? Infinity) - (b.t_ms ?? Infinity) || a.seq - b.seq)
}

/** 時間欄：距開始幾秒（+1.4 s）；approx（即時那組，ROY-792）前面加 ≈，因為是從只記到秒的稽核推的。算不出來是 —。 */
export function elapsed(tMs: number | null, approx: boolean): string {
  if (tMs === null) return '—'
  return `${approx ? '≈ ' : ''}+${(tMs / 1000).toFixed(1)} s`
}

/** 花費算得出來：決策模型或語言模型的紀錄裡有花費。即時那組沒有這些紀錄時不寫 $0（ROY-792）。 */
export function costKnown(data: Data): boolean {
  return data.judge.some((j) => j.cost_usd !== null) || data.llm.some((l) => l.cost_usd !== null)
}

export function stageMs(data: Data, id: string): number | null {
  return data.stages.find((s) => s.id === id)?.ms ?? null
}

/** 這一站被跳過（例：動作沒有題庫時決策模型那站，ROY-785）。跳過的站 ms 是 0，畫面寫「略過」不寫 0 ms（ROY-798）。 */
export function stageSkipped(data: Data, id: string): boolean {
  return data.stages.find((s) => s.id === id)?.state === 'skipped'
}

export function summary(data: Data) {
  const cost =
    data.judge.reduce((n, j) => n + (j.cost_usd ?? 0), 0) + data.llm.reduce((n, l) => n + (l.cost_usd ?? 0), 0)
  return {
    reps: data.reps_counted,
    totalMs: data.total_ms,
    mcp: data.calls.length,
    failed: failures(data).size,
    costUsd: cost,
  }
}

// ---- 即時那組（ROY-781 第 3b 階段）----------------------------------------------------------

/** 即時那組的 id：web- 加標準格式的 UUID（大小寫都收），跟後端 agent_log.live_set_id 同一個規則。 */
const LIVE_SET = /^web-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/
export const isLiveSet = (jobId: string) => LIVE_SET.test(jobId)

/** 即時那組還在做：每 2 秒重讀一次；連續 30 秒沒有新列就停（可以按「繼續」再開）。 */
export const POLL_MS = 2_000
export const IDLE_STOP_MS = 30_000

/** 這次讀到的有沒有新東西：稽核檔只會往後加列，看列數就夠。 */
export const hasNewRows = (shown: Data, next: Data) => next.calls.length !== shown.calls.length

/** 上次有新列到現在滿 30 秒了沒。 */
export const idleExpired = (lastChangeAt: number, now: number) => now - lastChangeAt >= IDLE_STOP_MS

// ---- 不屬於任何工作的呼叫（ROY-789）-------------------------------------------------------------

/** 不屬於任何工作的呼叫那一頁的 id（/agent-log/other）：跟後端 agent_log.OTHER_ID 同一個值。
 * 工作是 job_…、即時那組是 web-<uuid>，不會撞。後端回最近 50 列、最新的在前，t_ms 是 null。 */
export const OTHER_LOG = 'other'
export const isOther = (jobId: string) => jobId === OTHER_LOG
/** 後端最多回最近幾列（agent_log.OTHER_LIMIT）：只用在副標題「最近 50 筆」。 */
export const OTHER_MAX = 50

const pad = (n: number) => String(n).padStart(2, '0')

/** 時間欄（不屬於任何工作的列）：本地時間 HH:MM:SS；不是今天的前面加月/日，不是今年的再加年（列可能跨好幾天）。 */
export function clock(ts: string, now: Date = new Date()): string {
  const d = new Date(ts)
  if (Number.isNaN(d.getTime())) return '—'
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
  const sameYear = d.getFullYear() === now.getFullYear()
  if (sameYear && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) return time
  const day = `${pad(d.getMonth() + 1)}/${pad(d.getDate())}`
  return sameYear ? `${day} ${time}` : `${d.getFullYear()}/${day} ${time}`
}
