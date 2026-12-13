/**
 * 姿勢來源（ROY-761 T3b）：鏡頭、影片、重播骨架點，和之後的 Pi 來源，都照這個介面把 `PoseFrame` 推給即時頁（T4）。
 *
 * 介面是非同步推送：什麼時候有新的一幀由來源決定（影片逐幀回呼、計時器、WebSocket 訊息都行），呼叫端只給回呼。
 *
 *   const src = createVideoSource({ video, src: file })   // 或 createCameraSource、createReplaySource
 *   await src.start((f) => frames.push(f), { onReset: () => (frames.length = 0) })
 *   src.stats()  // { fps, msPerFrame, delegate? }
 *   src.size()   // { w, h }：原始畫面像素，engine 的 analyze 要用
 *   src.stop()
 *
 * 約定（新來源也要守）：
 * - 建立來源不載任何東西；`start` 才載（鏡頭權限、模型、夾具），準備好才 resolve，準備失敗就 reject、不推幀。
 * - 同一輪推出的 `t`（秒）嚴格遞增。時間倒回去（影片循環、拖回前面、重播重來）時，來源先清空自己的狀態（濾波、統計），
 *   呼叫 `onReset`，再推新的一輪；呼叫端收到 `onReset` 要清掉累積的幀。
 * - `p` 一律是 MediaPipe 33 點的順序，照原始畫面（不鏡像），座標 0–1。只有 17 點的來源（例：Pi 的 COCO）在來源裡轉成 33 格，缺的點 vis 給 0。
 * - 推出去的幀之後不再改，呼叫端可以直接存。
 * - `stop` 之後不再呼叫任何回呼；之後可以再 `start`。
 */
import type { PoseFrame } from '../types'

export type PoseSourceStats = {
  /** 最近約 1 秒每秒推出幾幀；剛開始或停住時是 0 */
  fps: number
  /** 最近約 1 秒平均每幀推論毫秒；不在本機推論（重播、Pi）是 null */
  msPerFrame: number | null
  /** MediaPipe 實際用的後端（GPU 建不起來會退 CPU）；不用 MediaPipe 的來源沒有這欄 */
  delegate?: 'GPU' | 'CPU'
}

export type PoseSourceEvents = {
  /** 時間倒回去、要重新開始一輪（見檔頭約定） */
  onReset?: () => void
  /** 來源自己結束：影片或重播播完（沒開循環）、鏡頭斷了 */
  onEnd?: () => void
  /** start 之後才出的錯（例：推論丟錯）；收到時來源已經停了 */
  onError?: (error: unknown) => void
}

export interface PoseSource {
  start(onFrame: (frame: PoseFrame) => void, events?: PoseSourceEvents): Promise<void>
  stop(): void
  stats(): PoseSourceStats
  size(): { w: number; h: number } | null
}

/** 算 `stats` 用：記最近 `windowMs` 內每一幀推出的時間與推論毫秒。 */
export class RateMeter {
  private marks: { at: number; ms: number | null }[] = []
  private readonly windowMs: number
  private readonly now: () => number

  constructor(windowMs = 1000, now: () => number = () => performance.now()) {
    this.windowMs = windowMs
    this.now = now
  }

  tick(ms: number | null = null) {
    this.marks.push({ at: this.now(), ms })
    this.trim()
  }

  reset() {
    this.marks = []
  }

  read(): Omit<PoseSourceStats, 'delegate'> {
    this.trim()
    const n = this.marks.length
    const span = n >= 2 ? this.marks[n - 1].at - this.marks[0].at : 0
    const ms = this.marks.flatMap((m) => (m.ms === null ? [] : [m.ms]))
    return {
      fps: span > 0 ? ((n - 1) * 1000) / span : 0,
      msPerFrame: ms.length > 0 ? ms.reduce((a, b) => a + b, 0) / ms.length : null,
    }
  }

  private trim() {
    const cut = this.now() - this.windowMs
    while (this.marks.length > 0 && this.marks[0].at < cut) this.marks.shift()
  }
}
