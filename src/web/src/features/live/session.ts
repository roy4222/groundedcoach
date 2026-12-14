/**
 * 即時頁的一段直播（ROY-764）：姿勢來源推幀 → 每 0.15 秒用規則引擎整段重算（每一幀另外看有沒有剛結算的一下，ROY-781）→ 判斷這組什麼時候結束 → 把錄好的片段交給頁面送 AI 教練。
 * 不碰 React：頁面換動作、來源、模型時 dispose 再建一個，錄到一半的片段直接丟掉、不上傳（Spec「自動分組」）。
 *
 * 一組什麼時候結束（`judgeSet`，時間都用幀的 t，鏡頭是經過的秒數、重播照倍速縮短）：
 * - 鏡頭（重播比照）：數到至少 1 下，而且最後一下結算（真的放到底）後 4 秒沒有新的一下；
 *   活動量離開「放開」就重新計算。結算 1 秒後開始倒數 3、2、1。使用者也可以按「結束這組」（至少 1 下）。
 * - 一段最長 55 秒（後端上限 60）：到了有 1 下以上就結束這組，沒有就丟掉重錄。
 * - 範例影片：沒有 4 秒規則和 55 秒上限，頁面看到「播完一輪」才呼叫 endSet('lap')。
 * 結束一組：交出片段（有同意才有）、次數歸零、累積的骨架清空，馬上開始錄下一段。
 * 「結束並看總結」（stop，ROY-781）：整段停下來，不再開下一段；有數到才交出，畫面停在最後的次數。
 * 暫停（pause／resume，ROY-781）：暫停時新來的幀只拿來畫骨架，不算進這組（不計次、不計時、不倒數），錄影也暫停。
 *   繼續之後幀的時間扣掉暫停的那段（鏡頭的時間是經過的秒數），這組的計時、4 秒規則、55 秒上限都接著暫停前算。
 *   Start 之前和 3、2、1 倒數時也是暫停狀態（頁面一建好 session 就先 pause）。
 * 這組的計時（clockFrom，ROY-796）：第一組從第一幀起算；自動結束後的下一組等開始動才起算（休息時畫面停在 00:00）。
 */
import { EXERCISES } from '@/lib/live/exercises'
import { analyze } from '@/lib/live/engine'
import type { PoseSource, PoseSourceStats } from '@/lib/live/sources/source'
import type { ExerciseId, LiveAnalysis, PhaseKey, PoseFrame } from '@/lib/live/types'
import type { Segment } from './recorder'

export const IDLE_SEC = 4
export const CAP_SEC = 55
/** 結算後幾秒開始顯示倒數 */
export const COUNTDOWN_AFTER_SEC = 1
export const TICK_MS = 150

export type SetEndReason = 'idle' | 'manual' | 'cap' | 'lap'

export type SetClock = {
  reps: number
  /** 最後一下的結算時間；還沒有就是 null */
  lastEnd: number | null
  /** 活動量最後一次離開「放開」的時間 */
  lastAway: number | null
  now: number
  /** 這段的第一幀 */
  segStart: number | null
}

/** 這組現在該不該結束（純函式）：end＝idle｜cap 結束這組、discard 丟掉重錄；countdown＝還剩幾秒（要顯示時）。 */
export function judgeSet(c: SetClock, idleSec = IDLE_SEC, capSec = CAP_SEC): { end: 'idle' | 'cap' | 'discard' | null; countdown: number | null } {
  if (c.segStart !== null && c.now - c.segStart >= capSec) return { end: c.reps > 0 ? 'cap' : 'discard', countdown: null }
  if (c.reps === 0 || c.lastEnd === null) return { end: null, countdown: null }
  const quiet = c.now - Math.max(c.lastEnd, c.lastAway ?? -Infinity)
  if (quiet >= idleSec) return { end: 'idle', countdown: null }
  return { end: null, countdown: quiet >= COUNTDOWN_AFTER_SEC ? Math.max(1, Math.ceil(idleSec - quiet)) : null }
}

/** 活動量第一次離開「放開」的幀時間（這組開始動的時候，ROY-796 的計時用）；還沒動回 null。 */
export function firstAwayAt(exercise: ExerciseId, angle: readonly (number | null)[], frames: readonly PoseFrame[]): number | null {
  const cfg = EXERCISES[exercise]
  for (let i = 0; i < angle.length; i++) {
    const a = angle[i]
    if (a != null && (cfg.dir === 'down' ? a : 180 - a) <= cfg.rest) return frames[i].t
  }
  return null
}

/** 活動量最後一次離開「放開」（< rest 門檻）的幀時間；照整段重算，不靠取樣，0.15 秒的重算間隔漏掉的動作也算得到。 */
export function lastAwayAt(exercise: ExerciseId, angle: readonly (number | null)[], frames: readonly PoseFrame[]): number | null {
  const cfg = EXERCISES[exercise]
  for (let i = angle.length - 1; i >= 0; i--) {
    const a = angle[i]
    if (a != null && (cfg.dir === 'down' ? a : 180 - a) <= cfg.rest) return frames[i].t
  }
  return null
}

export type SessionSnapshot = {
  state: 'starting' | 'live' | 'error'
  error: unknown
  analysis: LiveAnalysis | null
  /** 和 analysis.angle 一一對應的幀時間（曲線用；每次重算都是新陣列） */
  times: number[]
  /** 最新一幀的 t */
  now: number
  /**
   * 這組的計時從哪一幀的 t 起算（畫面的「這組做了多久」＝now − clockFrom）；還不起算是 null（顯示 00:00）。
   * 第一組（Start 之後）從第一幀起算；一組自動結束（4 秒規則、55 秒上限、丟掉重錄）後的下一組，等開始動
   * （活動量第一次離開「放開」）才起算，休息的時間不算進下一組（ROY-796）。
   */
  clockFrom: number | null
  countdown: number | null
  recording: boolean
  stats: PoseSourceStats
  size: { w: number; h: number } | null
}

export type SessionOptions = {
  exercise: ExerciseId
  source: PoseSource
  /** idle：鏡頭、重播的 4 秒規則和 55 秒上限；lap：範例影片（頁面判斷播完一輪） */
  rule: 'idle' | 'lap'
  /** 開一段錄影；這個來源不錄（範例影片）給 null */
  record: (() => Segment | null) | null
  /** 一組結束：clip 是這段影片（沒同意、不錄的來源是 null） */
  onSet: (set: { reason: SetEndReason; reps: number; clip: Promise<Blob> | null }) => void
  /**
   * 每一個算進這組的幀（時間已經扣掉暫停，和 Rep 的時間同一把尺）：留每一下的關鍵幀用（ROY-781 第 3a 階段）。
   * phase：最近一次重算的階段（沒有是 null），候選幀在起點時少留一點（ROY-793）。
   */
  onFrame?: (frame: PoseFrame, phase: PhaseKey | null) => void
  idleSec?: number
}

export class LiveSession {
  private frames: PoseFrame[] = []
  private latest: PoseFrame | null = null
  private segment: Segment | null = null
  private wantRecording = false
  private segStart: number | null = null
  /** 範例影片倒回開頭時，上一輪數到幾下（倒回比「播完一輪」先到時用） */
  private lapReps = 0
  private timer: ReturnType<typeof setInterval> | undefined
  private disposed = false
  /** 按過「結束並看總結」：不再重算、不再交出任何一組 */
  private stopped = false
  private paused = false
  /** 繼續後第一幀要把暫停的那段時間扣掉 */
  private gapPending = false
  /** 幀時間要扣掉的秒數（暫停累積的） */
  private offset = 0
  /** 上一個算進這組的幀，原本的時間 */
  private lastRaw: number | null = null
  /** 上一下結算之後到過頂點了（見 mayCount）：這時才每一幀看有沒有剛結算的一下 */
  private armed = true
  /** 這組的計時從第一幀起算（第一組）；false＝等開始動才起算（自動結束後的下一組） */
  private clockAtFirstFrame = true
  private snap: SessionSnapshot = { state: 'starting', error: null, analysis: null, times: [], now: 0, clockFrom: null, countdown: null, recording: false, stats: { fps: 0, msPerFrame: null }, size: null }
  private readonly listeners = new Set<() => void>()
  private readonly frameListeners = new Set<() => void>()
  private readonly o: SessionOptions

  constructor(o: SessionOptions) {
    this.o = o
  }

  async start(): Promise<void> {
    try {
      await this.o.source.start((f) => this.onFrame(f), {
        onReset: () => this.onReset(),
        onEnd: () => this.onEnd(),
        onError: (e) => this.fail(e),
      })
    } catch (e) {
      return this.fail(e)
    }
    if (this.disposed) return
    this.timer = setInterval(() => this.tick(), TICK_MS)
    this.newSet()
    this.update({ state: 'live' })
  }

  /**
   * 同意送雲端與否：開了就從現在重新開始這組並錄；關了就丟掉錄到一半的。
   * 不錄的來源（範例影片，record 是 null）只記下來：播完才整支送，沒有片段要重開，
   * 也不能清掉已經數到的骨架（ROY-764：播到一半按同意，第 1 下被切掉、只數到 9 下）。
   */
  setRecording(on: boolean) {
    if (this.wantRecording === on) return
    this.wantRecording = on
    if (this.snap.state === 'live' && this.o.record) this.newSet()
  }

  /**
   * 「結束並看總結」（ROY-781）：停下來源和重算，用到目前的幀最後算一次（final：最後一下放回起點、還在等結算的也算）。
   * 數到 1 下以上就交出這一組（onSet，reason 'manual'），0 下就丟掉錄到一半的、不交。畫面停在最後的次數（不歸零）。
   * 回傳這組數到幾下；已經停過或已經 dispose 回 0。
   */
  stop(): number {
    if (this.disposed || this.stopped) return 0
    this.stopped = true
    clearInterval(this.timer)
    const size = this.o.source.size()
    const frames = this.frames
    const analysis = size && frames.length ? analyze(this.o.exercise, frames, size.w, size.h, { final: true }) : this.snap.analysis
    const reps = analysis?.reps.length ?? 0
    // 先交出錄影再關來源：MediaRecorder 已經收到 stop，關鏡頭不會少掉最後一段
    const clip = reps > 0 ? (this.segment?.finish() ?? null) : null
    if (reps === 0) this.segment?.discard()
    this.segment = null
    this.o.source.stop()
    this.update({ analysis, times: frames.map((f) => f.t), countdown: null, recording: false })
    if (reps > 0) this.o.onSet({ reason: 'manual', reps, clip })
    return reps
  }

  /** 暫停：之後的幀不算進這組，錄影也暫停。 */
  pause() {
    if (this.paused || this.disposed || this.stopped) return
    this.paused = true
    this.segment?.pause?.()
  }

  /** 繼續：接著暫停前的時間算。 */
  resume() {
    if (!this.paused || this.disposed || this.stopped) return
    this.paused = false
    this.gapPending = true
    this.segment?.resume?.()
  }

  get isPaused() {
    return this.paused
  }

  /** 結束這組：使用者按（manual，至少 1 下）或範例影片播完一輪（lap）。 */
  endSet(reason: 'manual' | 'lap') {
    const reps = Math.max(this.snap.analysis?.reps.length ?? 0, reason === 'lap' ? this.lapReps : 0)
    if (this.disposed || this.stopped || (reason === 'manual' && reps === 0)) return
    this.finish(reason, reps)
  }

  /** 換動作、來源、離開頁面：錄到一半的丟掉、停來源，之後不再呼叫任何回呼。 */
  dispose() {
    this.disposed = true
    clearInterval(this.timer)
    this.segment?.discard()
    this.segment = null
    this.o.source.stop()
    this.frames = []
  }

  readonly subscribe = (fn: () => void) => {
    this.listeners.add(fn)
    return () => void this.listeners.delete(fn)
  }
  readonly getSnapshot = () => this.snap
  /** 每一幀都通知（畫骨架用），和每 0.15 秒的重算分開，面板不用跟著每幀重畫。 */
  readonly subscribeFrame = (fn: () => void) => {
    this.frameListeners.add(fn)
    return () => void this.frameListeners.delete(fn)
  }
  readonly getFrame = () => this.latest

  private onFrame(f: PoseFrame) {
    if (this.disposed || this.stopped) return
    this.latest = f
    if (!this.paused) {
      if (this.gapPending && this.lastRaw !== null) {
        const prev = this.frames.at(-1)
        const step = prev && this.frames.length > 1 ? prev.t - this.frames.at(-2)!.t : 1 / 30
        this.offset += Math.max(0, f.t - this.lastRaw - step)
      }
      this.gapPending = false
      this.lastRaw = f.t
      const g = this.offset ? { ...f, t: f.t - this.offset } : f
      this.frames.push(g)
      this.segStart ??= g.t
      this.o.onFrame?.(g, this.snap.analysis?.phase ?? null)
      if (this.snap.state === 'live' && this.armed) this.watchSettle()
    }
    for (const fn of [...this.frameListeners]) fn()
  }

  /**
   * 每一幀都看有沒有剛結算的一下（ROY-781 驗收：一下結束後 0.7 秒內跳次數），不用等 0.15 秒一次的重算：
   * 次數變多就拿這次的結果馬上重算一次（tick，畫面跟著更新）；沒變就不通知畫面，面板照樣每 0.15 秒重畫。
   * 結算本身照規則引擎（放到底後 0.5 秒、平滑要等後面 2 幀），這裡只省掉等下一次重算的那段（最多 0.15 秒）。
   * ROY-796：剛過了到位、剛有做到一半的檢查超過門檻，也一樣馬上通知（一下最多多通知幾次）。
   */
  private watchSettle() {
    const size = this.o.source.size()
    if (!size) return
    const analysis = analyze(this.o.exercise, this.frames, size.w, size.h)
    const prev = this.snap.analysis
    // ROY-796：做到一半的這一下剛過了到位（頁面要送 peak）、剛有一條做到一半的檢查超過門檻（提醒）也馬上通知，不等 0.15 秒的重算
    const fixes = (a: LiveAnalysis | null) => a?.pending?.checks.filter((c) => c.outcome === 'fix').length ?? 0
    const peaked = analysis.pending?.pastTop === true && prev?.pending?.pastTop !== true
    if (analysis.reps.length > (prev?.reps.length ?? 0) || peaked || fixes(analysis) > fixes(prev)) this.tick(false, analysis)
  }

  /**
   * 上一下結算之後有沒有到過頂點（活動量 < active）：規則引擎要先到頂點、再放到底才結算下一下，沒到過就不可能剛好結算，
   * 每一幀的重算可以省掉；到過頂點、還在等結算的這段才每一幀看。用最近一次重算的平滑角度判斷：
   * 最多晚 0.15 秒看到頂點，但從頂點放到底再結算遠比這久，不會漏。
   */
  private mayCount(analysis: LiveAnalysis | null, frames: readonly PoseFrame[]): boolean {
    if (!analysis) return true
    const cfg = EXERCISES[this.o.exercise]
    const since = analysis.reps.at(-1)?.end ?? -Infinity
    for (let i = analysis.angle.length - 1; i >= 0 && frames[i].t > since; i--) {
      const a = analysis.angle[i]
      if (a != null && (cfg.dir === 'down' ? a : 180 - a) < cfg.active) return true
    }
    return false
  }

  private onReset() {
    if (this.stopped) return
    this.lapReps = this.snap.analysis?.reps.length ?? 0
    this.newSet()
  }

  /**
   * 範例影片播完（只播一輪）：用全部的幀算最後一次、停止重算，交出這一組。
   * 最後一次用播完的收尾（final）：最後一下已經放回起點、還在等結算的也算進去，和後端一樣（engine 的 AnalyzeOptions）。
   * 畫面停在這組的次數，和右邊這組的 AI 教練結果對得上；不像循環播放那樣歸零重數。
   * 鏡頭斷線（idle 規則）不在這裡處理。
   */
  private onEnd() {
    if (this.disposed || this.stopped || this.o.rule !== 'lap') return
    this.tick(true)
    clearInterval(this.timer)
    const reps = this.snap.analysis?.reps.length ?? 0
    const clip = this.segment?.finish() ?? null
    this.segment = null
    this.update({ recording: false })
    this.o.onSet({ reason: 'lap', reps, clip })
  }

  /** final：來源已經結束，最後一次重算（見 onEnd）。pre：剛算好的結果（watchSettle），不用再算一次。 */
  private tick(final = false, pre?: LiveAnalysis) {
    if (this.paused && !final) return
    const size = this.o.source.size()
    const frames = this.frames
    const now = frames.at(-1)?.t ?? this.snap.now
    const analysis = pre ?? (size && frames.length ? analyze(this.o.exercise, frames, size.w, size.h, { final }) : null)
    let countdown: number | null = null
    if (this.o.rule === 'idle' && frames.length) {
      const reps = analysis?.reps ?? []
      const lastAway = analysis ? lastAwayAt(this.o.exercise, analysis.angle, frames) : null
      const j = judgeSet({ reps: reps.length, lastEnd: reps.at(-1)?.end ?? null, lastAway, now, segStart: this.segStart }, this.o.idleSec)
      if (j.end === 'discard') {
        this.clockAtFirstFrame = false
        return this.newSet()
      }
      if (j.end) return this.finish(j.end, reps.length)
      countdown = j.countdown
    }
    this.armed = this.mayCount(analysis, frames)
    const clockFrom = this.snap.clockFrom ?? (this.clockAtFirstFrame ? (frames[0]?.t ?? null) : analysis ? firstAwayAt(this.o.exercise, analysis.angle, frames) : null)
    this.update({ analysis, times: frames.map((f) => f.t), now, clockFrom, countdown, stats: this.o.source.stats(), size })
  }

  private finish(reason: SetEndReason, reps: number) {
    const clip = this.segment?.finish() ?? null
    this.segment = null
    this.clockAtFirstFrame = false
    this.newSet()
    this.o.onSet({ reason, reps, clip })
  }

  /** 次數歸零、骨架清空；有同意就開新的一段（舊的那段還沒交出就丟掉）。 */
  private newSet() {
    this.segment?.discard()
    this.segment = this.wantRecording && this.o.record ? this.o.record() : null
    this.frames = []
    this.segStart = null
    this.offset = 0
    this.lastRaw = null
    this.gapPending = false
    this.armed = true
    if (this.paused) this.segment?.pause?.()
    this.update({ analysis: null, times: [], clockFrom: null, countdown: null, recording: this.segment !== null })
  }

  private fail(error: unknown) {
    if (this.disposed) return
    clearInterval(this.timer)
    this.segment?.discard()
    this.segment = null
    this.update({ state: 'error', error, recording: false })
  }

  private update(patch: Partial<SessionSnapshot>) {
    if (this.disposed) return
    this.snap = { ...this.snap, ...patch }
    for (const fn of [...this.listeners]) fn()
  }
}
