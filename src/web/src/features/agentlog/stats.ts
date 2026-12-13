import type { z } from 'zod'
import type { McpCalls } from '@contracts/mcp_calls'

/**
 * Agent 流程紀錄頁的數字（ROY-787）：全部從 `GET /api/jobs/{job_id}/mcp/calls` 算，畫面不寫死。
 * 驗收：流程圖每一格的次數加起來＝稽核裡這一組的列數；時間軸一列一次呼叫。
 */
export type Data = z.output<typeof McpCalls>
export type Call = Data['calls'][number]
export type JudgeCall = Data['judge'][number]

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

/** 要標顏色的列：MCP 回錯，或決策模型不是 ok（逾時、失敗、改用規則判斷）。 */
export function isFailed(call: Call, judge?: JudgeCall): boolean {
  return !call.ok || (judge !== undefined && judge.outcome !== 'ok')
}

export function nsStats(data: Data, ns: string) {
  const calls = data.calls.filter((c) => c.namespace === ns)
  const judges = judgeFor(data)
  return {
    n: calls.length,
    failed: calls.filter((c) => isFailed(c, judges.get(c.seq))).length,
    median: median(calls.map((c) => c.ms)),
  }
}

/** 時間軸：一列一次呼叫，照開始時間排；同時開始的照稽核順序（結束先後）。算不出時間的排最後。 */
export function timeline(data: Data): Call[] {
  return [...data.calls].sort((a, b) => (a.t_ms ?? Infinity) - (b.t_ms ?? Infinity) || a.seq - b.seq)
}

export function stageMs(data: Data, id: string): number | null {
  return data.stages.find((s) => s.id === id)?.ms ?? null
}

export function summary(data: Data) {
  const judges = judgeFor(data)
  const cost =
    data.judge.reduce((n, j) => n + (j.cost_usd ?? 0), 0) + data.llm.reduce((n, l) => n + (l.cost_usd ?? 0), 0)
  return {
    reps: data.reps_counted,
    totalMs: data.total_ms,
    mcp: data.calls.length,
    failed: data.calls.filter((c) => isFailed(c, judges.get(c.seq))).length,
    costUsd: cost,
  }
}
