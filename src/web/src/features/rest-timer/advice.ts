import type { z } from 'zod'
import type { RestAdvice } from '@contracts/rest_advice'
import { api } from '@/lib/api/client'
import { on } from '@/lib/events'
import { defineStrings } from '@/lib/i18n'
import type { RestState, RestTimer } from './timer'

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

/** 倒數起點和錄完那刻差多少毫秒內算同一刻（兩邊都在同一次 set_end 裡記時間，實際只差幾毫秒）。 */
const SAME_MOMENT_MS = 500
const startedAtOf = (s: { endsAt: number; totalSec: number }) => s.endsAt - s.totalSec * 1000

/**
 * 頁面內錄完（set_end）的倒數先用預設秒數；這組分析完（set_end 之後第一個 job_done）帶 session 就去問建議，
 * 問到就改成建議秒數，起點維持錄完那刻（問建議的時間也算在休息裡），面板換成後端給的理由。
 * 只改「錄完自動開始、還在跑、使用者沒調過」的那次倒數：手動 ±15、關掉、已經開始下一次倒數，晚到的建議都作廢；
 * 問不到（404、逾時、格式不合）就維持預設值。建議秒數已經過完時，timer 會直接轉成休息結束。回傳取消訂閱的函式。
 * 已經結束過的工作再發一次 job_done（例：回到舊的分析中頁，輪詢一次就結束）不算這組的分析。
 * now 要和 timer 用同一個時鐘（global.tsx 的 timer 用 Date.now）。
 */
export function retargetOnJobDone(timer: RestTimer, now: () => number = Date.now): () => void {
  /** 每次 set_end 加一：問建議途中又錄了一組，上一組的建議作廢 */
  let round = 0
  /** 還在等 job_done 的那組錄完的時間；拿到第一個 job_done 就清掉 */
  let setEndAt: number | null = null
  /** 那組錄完自動開始的倒數。調過、關掉、重開、結束都會換成新的狀態物件，比對同一個物件就知道沒被動過 */
  let auto: Extract<RestState, { phase: 'running' }> | null = null
  /** 發過 job_done 的工作：同一個工作再發一次不算新的分析結果 */
  const seenJobs = new Set<string>()

  const offTimer = timer.subscribe(() => {
    const state = timer.get()
    if (setEndAt === null || auto || state.phase !== 'running') return
    if (Math.abs(startedAtOf(state) - setEndAt) <= SAME_MOMENT_MS) auto = state
  })
  const offSetEnd = on('set_end', () => {
    round += 1
    setEndAt = now()
    auto = null
  })
  const offJobDone = on('job_done', ({ jobId, state, sessionId }) => {
    if (seenJobs.has(jobId)) return
    seenJobs.add(jobId)
    if (setEndAt === null) return
    const target = auto
    setEndAt = null
    auto = null
    if (state !== 'done' || !sessionId || !target || timer.get() !== target) return
    const mine = round
    // 問不到時 restPlan 回預設值，這裡不用（維持原本的倒數），所以預設秒數填什麼都一樣
    void restPlan(sessionId, async () => target.totalSec, target.totalSec).then((plan) => {
      if (plan.source !== 'advice' || mine !== round || timer.get() !== target) return
      planStore.set(plan)
      timer.start(plan.seconds, startedAtOf(target))
    })
  })
  return () => {
    offTimer()
    offSetEnd()
    offJobDone()
  }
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
