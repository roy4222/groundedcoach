/**
 * 錄一組的流程（不碰 React，單元測試用假的 MediaRecorder 與假時鐘）：
 * 開始 → 到「上限減尾巴、再減餘裕」自動停，或使用者按停 → 發一次「一組結束」→ 多錄一小段尾巴 → 真的停 → 交出影片。
 * 尾巴是因為已出貨的 iOS 可能掉最後幾格。計時器只會晚、不會早，所以自動停再提早一段餘裕：
 * 錄滿的一組短於上限，才不會被上傳檢查或後端擋成「影片太長」（超過 max_duration_sec 就擋）。
 */

/** 按停之後多錄的毫秒數（票面：約 0.5–1 秒）。 */
export const TAIL_MS = 750
/** 自動停再提早的毫秒數：計時器晚到時（手機忙、切到背景）的餘裕。 */
export const MARGIN_MS = 500
/** 開錄前倒數幾秒（讓人走到定位）。 */
export const COUNTDOWN_SEC = 3
/** 每隔多久收一段資料：錄很久時不會全部擠在最後一次。 */
const TIMESLICE_MS = 1000

/** MediaRecorder 用到的部分；測試用假的。 */
export type RecorderLike = Pick<MediaRecorder, 'state' | 'mimeType' | 'start' | 'stop' | 'ondataavailable' | 'onstop'>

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

export type Take = { blob: Blob; mimeType: string; durationMs: number }

export type RecordingOptions = {
  /** 長度上限（毫秒），含尾巴；錄滿時的總長約是上限減 MARGIN_MS */
  maxMs: number
  tailMs?: number
  /** 這次錄影用的格式（recorder.mimeType 是空字串時用它） */
  mimeType: string
  /** 一組結束：使用者按停或到上限，只會呼叫一次；取消、瀏覽器自己停都不算 */
  onSetEnd: () => void
  /** 錄好的影片 */
  onDone: (take: Take) => void
  clock?: Clock
}

export type Recording = {
  /** 使用者按停（到上限時也走這裡）；重複呼叫無效 */
  stop: () => void
  /** 放棄這段（離開頁面、重錄）：不發一組結束、不交影片 */
  cancel: () => void
  readonly startedAt: number
}

export function startRecording(recorder: RecorderLike, opts: RecordingOptions): Recording {
  const clock = opts.clock ?? realClock
  const tailMs = opts.tailMs ?? TAIL_MS
  const chunks: Blob[] = []
  let stopping = false
  let cancelled = false
  let tailTimer: unknown
  let autoStop: unknown

  recorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data)
  }
  recorder.onstop = () => {
    // 瀏覽器自己停（相機被別的 App 搶走、軌道結束）：交出已錄的部分，但不算一組結束，之後也不再自動停
    stopping = true
    clock.clearTimeout(autoStop)
    clock.clearTimeout(tailTimer)
    if (cancelled) return
    const mimeType = recorder.mimeType || opts.mimeType
    opts.onDone({ blob: new Blob(chunks, { type: mimeType }), mimeType, durationMs: clock.now() - startedAt })
  }

  const startedAt = clock.now()
  recorder.start(TIMESLICE_MS)

  const finish = () => {
    if (recorder.state !== 'inactive') recorder.stop()
  }
  const stop = () => {
    if (stopping || cancelled) return
    stopping = true
    clock.clearTimeout(autoStop)
    opts.onSetEnd()
    tailTimer = clock.setTimeout(finish, tailMs)
  }
  autoStop = clock.setTimeout(stop, Math.max(0, opts.maxMs - tailMs - MARGIN_MS))

  return {
    startedAt,
    stop,
    cancel: () => {
      if (cancelled) return
      cancelled = true
      clock.clearTimeout(autoStop)
      clock.clearTimeout(tailTimer)
      finish()
    },
  }
}
