import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { Level } from '@contracts/user_profile'
import { on } from '@/lib/events'

/**
 * 組間休息倒數（不碰 React，單元測試用假時鐘）。
 * 剩幾秒一律用「結束時間 − 現在」算：切到背景、手機鎖屏時計時器會被瀏覽器暫停，回來照時間差算，不是接著倒。
 */

/** 加減一次的秒數。 */
export const STEP_SEC = 15
/** 最多休息幾秒（和 RestAdvice.seconds 的上限一致）。 */
export const MAX_REST_SEC = 600
/** 目錄或背景讀不到時的休息秒數（目錄範例裡新手的值，寧可多休息）。 */
export const FALLBACK_REST_SEC = 90

export type RestState =
  | { phase: 'idle' }
  | { phase: 'running'; endsAt: number; totalSec: number }
  | { phase: 'done'; totalSec: number }

export type Clock = {
  now: () => number
  setTimeout: (fn: () => void, ms: number) => unknown
  clearTimeout: (id: unknown) => void
}

const realClock: Clock = {
  now: () => Date.now(),
  setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeout: (id) => globalThis.clearTimeout(id as ReturnType<typeof setTimeout>),
}

export type RestTimer = {
  get: () => RestState
  /** 狀態變了就通知；回傳取消函式（可直接給 useSyncExternalStore） */
  subscribe: (listener: () => void) => () => void
  /** 從 startedAt（預設現在）開始倒數 sec 秒 */
  start: (sec: number, startedAt?: number) => void
  /** 加減秒數；減到 0 就算休息結束；結束後按加會再倒數那麼多秒 */
  adjust: (deltaSec: number) => void
  dismiss: () => void
  /** 現在還剩幾秒（無條件進位）；不在倒數回 0 */
  remaining: () => number
  /** 時間到了就轉成結束（回前景、畫面計時時呼叫；計時器被暫停過也會補上） */
  sync: () => void
}

export function createRestTimer(opts: { clock?: Clock; onDone?: () => void } = {}): RestTimer {
  const clock = opts.clock ?? realClock
  const listeners = new Set<() => void>()
  let state: RestState = { phase: 'idle' }
  let timer: unknown

  const set = (next: RestState) => {
    state = next
    clock.clearTimeout(timer)
    if (next.phase === 'running') timer = clock.setTimeout(sync, Math.max(0, next.endsAt - clock.now()))
    for (const listener of [...listeners]) listener()
  }
  function sync() {
    if (state.phase !== 'running' || clock.now() < state.endsAt) return
    set({ phase: 'done', totalSec: state.totalSec })
    opts.onDone?.()
  }
  const clampSec = (sec: number) => Math.min(MAX_REST_SEC, Math.max(0, Math.round(sec)))

  return {
    get: () => state,
    subscribe: (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    start: (sec, startedAt = clock.now()) => {
      const totalSec = clampSec(sec)
      set({ phase: 'running', endsAt: startedAt + totalSec * 1000, totalSec })
      sync()
    },
    adjust: (deltaSec) => {
      if (state.phase === 'done' && deltaSec > 0) {
        set({ phase: 'running', endsAt: clock.now() + clampSec(deltaSec) * 1000, totalSec: clampSec(deltaSec) })
        return
      }
      if (state.phase !== 'running') return
      const now = clock.now()
      const leftMs = Math.min(MAX_REST_SEC * 1000, Math.max(0, state.endsAt - now + deltaSec * 1000))
      set({ phase: 'running', endsAt: now + leftMs, totalSec: clampSec(state.totalSec + deltaSec) })
      sync()
    },
    dismiss: () => set({ phase: 'idle' }),
    remaining: () => (state.phase === 'running' ? Math.max(0, Math.ceil((state.endsAt - clock.now()) / 1000)) : 0),
    sync,
  }
}

type CatalogData = z.output<typeof Catalog>
type LevelName = z.output<typeof Level>

/** 目錄裡這個動作、這個程度的休息秒數；動作不在目錄或還沒有秒數回 null。 */
export function restSecondsFor(catalog: CatalogData, exerciseId: string, level: LevelName): number | null {
  return catalog.exercises.find((e) => e.id === exerciseId)?.rest_sec_by_level?.[level] ?? null
}

/**
 * 聽「一組結束」：一收到就記下時間，查到建議秒數後從那個時間點開始倒數（查詢的時間也算在休息裡）。
 * 回傳取消訂閱的函式。
 */
export function startOnSetEnd(
  timer: RestTimer,
  secondsFor: (exercise: string) => Promise<number>,
  now: () => number = () => Date.now(),
): () => void {
  let latest = 0
  return on('set_end', ({ exercise }) => {
    const startedAt = now()
    const request = ++latest
    void secondsFor(exercise)
      .catch(() => FALLBACK_REST_SEC)
      .then((sec) => {
        if (request === latest) timer.start(sec, startedAt)
      })
  })
}
