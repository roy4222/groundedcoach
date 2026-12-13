/**
 * 每結算一下就產生「這一下」的事件（ROY-781）：教練要講的那一句（`@/lib/coach/live`）、畫面中央跳的次數、稱讚語音。
 * - 直接訂閱 LiveSession：規則引擎每 0.15 秒重算，次數一變多，在同一個呼叫裡記下結算時間（performance.now）。
 *   之後畫面畫出次數的時間由 RepPop 量，兩個相減就是「規則結算 → 次數出現」的延遲（recordLatency）。
 * - 次數歸零（這組結束、換下一組）時教練重來：長句數、講過的規則、連續做對都重算。
 * - 同一次重算一次多了兩下以上（很少見）：每一下都餵給教練，畫面只跳最後一下。
 */
import { useEffect, useRef, useState } from 'react'
import { createRepCoach, type CoachSay, type ModelRep } from '@/lib/coach/live'
import type { Lang } from '@/lib/i18n'
import type { ExerciseId } from '@/lib/live/types'
import type { LiveSession } from './session'

export type RepEvent = {
  say: CoachSay
  /** 規則結算、這一下第一次出現在重算結果裡的時間（performance.now） */
  settledAt: number
  /** 這一下的結束點（影片或鏡頭時間）到結算那一幀隔了幾秒：結算本身要等放到底後再過一小段 */
  repEndToSettleSec: number
  /** 決策模型對這一下的看法：第 2 階段才補上（見 ModelRep），第 1 階段一律 null，顏色和句子只看前端規則 */
  model: ModelRep | null
}

/**
 * 每一下量到的延遲；開發模式另外掛在 window.__gcRepLatency。
 * settleToCommitMs：規則結算到次數掛進畫面（React 提交，下一個畫面就畫出來）；settleToPaintMs：到下一個畫面真的來（看機器的畫面節奏）。
 */
export type RepLatency = { n: number; tone: CoachSay['tone']; settleToCommitMs: number; settleToPaintMs: number; repEndToSettleSec: number }
export const repLatencies: RepLatency[] = []

export function recordLatency(x: RepLatency) {
  repLatencies.push(x)
  if (import.meta.env.DEV) {
    ;(globalThis as unknown as { __gcRepLatency?: RepLatency[] }).__gcRepLatency = repLatencies
    console.debug(`[live] rep ${x.n} ${x.tone}: settle→commit ${x.settleToCommitMs.toFixed(1)} ms, settle→paint ${x.settleToPaintMs.toFixed(1)} ms, rep end→settle ${x.repEndToSettleSec.toFixed(2)} s`)
  }
}

export function useRepFeed(session: LiveSession | null, exercise: ExerciseId, lang: Lang, onRep?: (e: RepEvent) => void): RepEvent | null {
  // 記下事件屬於哪個 session：換 session（換來源、重新開始）時，上一個的最後一下不再顯示
  const [last, setLast] = useState<{ session: LiveSession; event: RepEvent } | null>(null)
  const onRepRef = useRef(onRep)
  useEffect(() => {
    onRepRef.current = onRep
  }, [onRep])

  useEffect(() => {
    if (!session) return
    const coach = createRepCoach({ exercise, lang })
    let seen = 0
    const check = () => {
      const snap = session.getSnapshot()
      const reps = snap.analysis?.reps ?? []
      if (reps.length === 0) {
        if (seen > 0) coach.reset()
        seen = 0
        return
      }
      if (reps.length <= seen) {
        seen = reps.length
        return
      }
      const settledAt = performance.now()
      let last: RepEvent | null = null
      for (let i = seen; i < reps.length; i++) last = { say: coach.next(reps[i], i + 1), settledAt, repEndToSettleSec: snap.now - reps[i].end, model: null }
      seen = reps.length
      setLast({ session, event: last! })
      onRepRef.current?.(last!)
    }
    check()
    return session.subscribe(check)
  }, [session, exercise, lang])

  return last && last.session === session ? last.event : null
}
