import type { z } from 'zod'
import type { RestAdvice } from '@contracts/rest_advice'
import { api } from '@/lib/api/client'
import { on } from '@/lib/events'
import { defineStrings } from '@/lib/i18n'

/**
 * 倒數開始前先問休息建議（C1c 的 GET /api/sessions/{session_id}/rest）。
 * 秒數由後端依程度與速度衰退算好，前端只顯示秒數與理由，不自己調。
 * 沒有 session（例：剛錄完、還沒分析）、端點回錯（404 等）、逾時、格式不合 → 退回目錄的 rest_sec_by_level，標「預設值」。
 */
export type Advice = z.output<typeof RestAdvice>

/** 問建議最多等幾秒；超過就用預設值（休息不能一直卡著不開始）。 */
export const ADVICE_TIMEOUT_MS = 5000

export type RestPlan =
  | { source: 'advice'; seconds: number; reason: Advice['reason']; velocityLossPct: number | null }
  | { source: 'default'; seconds: number }

/**
 * sessionId 有值就先問建議；問不到才呼叫 fallbackSeconds（目錄的預設秒數）。
 * 目錄也讀不到時用 lastResortSec（呼叫的人給，例：timer.ts 的 FALLBACK_REST_SEC），倒數一定開得起來。
 */
export async function restPlan(
  sessionId: string | null,
  fallbackSeconds: () => Promise<number>,
  lastResortSec: number,
  timeoutMs = ADVICE_TIMEOUT_MS,
): Promise<RestPlan> {
  if (sessionId) {
    try {
      const advice = await api.get<Advice>('/api/sessions/{session_id}/rest', {
        params: { session_id: sessionId },
        timeoutMs,
      })
      return {
        source: 'advice',
        seconds: advice.seconds,
        reason: advice.reason,
        velocityLossPct: advice.basis.velocity_loss_pct,
      }
    } catch (error) {
      console.warn('[rest] 休息建議讀不到，用預設秒數', error)
    }
  }
  const seconds = await fallbackSeconds().catch(() => lastResortSec)
  return { source: 'default', seconds }
}

/** 這次倒數用的是哪個計畫（畫面顯示理由或「預設值」用）；跟倒數本身分開存。 */
let current: RestPlan | null = null
const listeners = new Set<() => void>()

export const planStore = {
  get: (): RestPlan | null => current,
  set: (plan: RestPlan | null) => {
    current = plan
    for (const listener of [...listeners]) listener()
  },
  subscribe: (listener: () => void) => {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },
}

/**
 * 給倒數用：問到計畫就記進 planStore、回傳秒數。連按兩次時，晚到的舊結果不會蓋掉新的。
 * clearPlan() 在關掉倒數時呼叫，讓還在路上的結果作廢。
 */
let planSeq = 0
export async function planSeconds(
  sessionId: string | null,
  fallbackSeconds: () => Promise<number>,
  lastResortSec: number,
): Promise<number> {
  const mine = ++planSeq
  const plan = await restPlan(sessionId, fallbackSeconds, lastResortSec)
  if (mine === planSeq) planStore.set(plan)
  return plan.seconds
}
export function clearPlan() {
  planSeq += 1
  planStore.set(null)
}

/** 分析結束時記下工作對到的 session（分析中頁按「開始休息」時用）。回傳取消訂閱的函式。 */
const sessionOfJob = new Map<string, string>()
export function rememberJobSessions(): () => void {
  return on('job_done', ({ jobId, sessionId }) => {
    if (sessionId) sessionOfJob.set(jobId, sessionId)
  })
}
export function sessionForJob(jobId: string): string | null {
  return sessionOfJob.get(jobId) ?? null
}

/** 倒數面板上「理由／預設值」那一行的字（放這裡，不動 rest-timer 的共用字串檔）。 */
export const adviceStrings = defineStrings({
  en: {
    defaultValue: 'Default',
    defaultHint: 'No advice for this set yet; using the default rest for your level.',
  },
  zh: {
    defaultValue: '預設值',
    defaultHint: '這組還沒有休息建議，先用你這個程度的預設秒數。',
  },
})
