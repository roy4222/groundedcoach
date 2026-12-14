/**
 * 即時頁每一下經後端問決策模型（ROY-781 第 3a 階段，12/13 Boss 第 4、5 輪定案）。不碰 React：頁面一個動作建一個，
 * session 每一幀交給 capture（留候選幀），useRepFeed 每結算一下呼叫 ask。
 * - 只有使用者同意送雲端（setConsent）才做事：沒同意不留候選幀、不打端點，畫面和以前一樣。
 * - 每結算一下：挑三張關鍵幀（keyframes.ts）、連同瀏覽器規則的結果（換成後端的規則 id）送 `POST /api/live/reps`。
 *   一下還沒回又來一下照樣送（後端有每分鐘、每組、同時三個上限，滿了回 429、503，這一下就沒有模型結果）。
 * - ask 最多等 1.5 秒：沒回、逾時、出錯、404、429、503、422、回應不合合約、model.judgeable 是 false → null（只看規則）。
 *   逾時的請求不取消：晚到的 200 不改顏色，但後端的紀錄已經寫了，照樣算「這組拿過 200」（AI 流程紀錄的連結）。
 *   等多久只有開發模式（dev server、e2e）能用 `?judgeWait=<毫秒>` 改（`judgeWaitMs`），正式建置一律 1.5 秒。
 * - 404（GC_LIVE_JUDGE 沒開）一次之後，這一組不再送；下一組（newSet）再試一次。
 * - set_key：每組一個 UUID（重新開始、下一組換新的），後端稽核的 job_id 是 `web-<set_key>`。
 * - AI 流程紀錄的連結（ROY-793，#127 審查 P2-3）：只認「目前這組」的 200（logSetKey）；換組時剛結束這組的移到
 *   prevLogSetKey（畫面寫明「上一組」；它沒拿過 200 就是 null、沒有連結，ROY-794），上一組晚到的 200 也只會算進「上一組」，
 *   不會蓋掉這組、也不會被當成這組。一下都沒結算的那段不算一組。
 * - 候選幀（ROY-793，P2-2）：capture 帶最近一次重算的階段；在起點（或看不到）、而且上一下結算後沒動過時只留最近 1.5 秒（keyframes.ts）。
 * - 分兩段送（ROY-796 第 2 個 PR，B；合約 `meta.phase`，contracts/api.md 第 8 節）：
 *   - peak：這一下過了到位（useRepFeed 看 analysis.pending）就送 meta（phase peak，不帶 rules）＋已經有的關鍵幀
 *     （`peakKeyframeTimes`：彎舉是 bottom、mid，深蹲只有 bottom），模型在使用者放下時就開始判斷。
 *   - final：這一下結算時（ask）送 meta（phase final＋最終規則，不帶圖），一定等 peak 的請求有結果（回應、錯誤、自己放棄）
 *     才送：後端只等「已經收到」的 peak，很小的 final 比帶圖的 peak 先到就變成 no_peak、peak 的錢白花。
 *     peak 被擋（429、503、連不上）照樣送 final（後端只靠規則）；peak 回 404＝端點沒開，不送 final、這組不再送。
 *   - 安全上限照舊是 waitMs（1.5 秒），從結算（ask）起算；peak 早就回來的話，結算後只差 final 一來一回就定案。
 *   - 沒送 peak 的那一下（還沒過到位就結算、peak 沒幀可送）照舊送整包（不給 phase）。
 *   - 換組（newSet）丟掉還沒結算的 peak；離開頁面（dispose）取消還在路上的請求。晚到的結果由 useRepFeed 的世代擋掉。
 *   - 開發模式（e2e、量延遲）可以用 `?peak=0` 關掉 peak（`peakOn`），正式建置一律開。
 *   - 開發模式每一下的時間線掛在 `window.__gcJudgeTimeline`（到位→送 peak→peak 回→結算→送 final→final 回，毫秒）。
 */
import { LIVE_REP_LIMITS, LiveRepPeak, LiveRepResult } from '@contracts/live_rep'
import { BONES } from '@/components/hud/skeleton'
import { currentSource } from '@/lib/api/source'
import type { ModelRep } from '@/lib/coach/live'
import { hasBackendRules, KEYFRAME_ROLES, keyframeTimes, modelRep, peakKeyframeTimes, repRules, type RepRule } from '@/lib/live/repJudge'
import { EXERCISES } from '@/lib/live/exercises'
import type { ExerciseId, PhaseKey, PoseFrame, Rep } from '@/lib/live/types'
import { FrameRing, type Draw, type Picked } from './keyframes'

export const LIVE_REPS_PATH = '/api/live/reps'
/** 顏色、分數、Coach G 等模型最多這麼久（第 5 輪定案；ROY-796 起從結算起算的安全上限）。 */
export const JUDGE_WAIT_MS = 1500
/** 請求本身最多等多久就放棄（結果早就不用了，只是不讓連線一直掛著）。 */
const REQUEST_TIMEOUT_MS = 10_000

/** 開發模式 `?peak=0` 關掉 peak（量「不送 peak」的延遲、e2e 比較用）；正式建置一律開。 */
export function peakOn(param: string | null, dev: boolean): boolean {
  return !(dev && param === '0')
}

/** peak 請求的結果：ok＝200 合合約；fail＝被擋、出錯、不合合約、取消；off＝404（端點沒開）。 */
type PeakOutcome = 'ok' | 'fail' | 'off'
/** 過了到位的這一下（useRepFeed 給的）：起點、到位（秒，這組的時間）、送的那刻這組的時間 */
export type PeakAt = { start: number; top: number; now: number }

/** 開發模式量延遲用：每一下的時間線（performance.now，毫秒；沒發生是 undefined）。 */
export type JudgeTimeline = {
  setKey: string
  n: number
  /** 到位那刻到送 peak 那刻，這組的時間差了幾毫秒 */
  topToPeakMs?: number
  peakAt?: number
  peakSentAt?: number
  peakDoneAt?: number
  peakStatus?: number | 'error'
  settleAt?: number
  finalSentAt?: number
  finalDoneAt?: number
  finalStatus?: number | 'error'
  /** 這一下送整包（沒有 peak） */
  whole?: boolean
}
export const judgeTimeline: JudgeTimeline[] = []

/** multipart 的分隔線和標頭留的空間：整包要在後端的 1,000,000 bytes 以內。 */
const BODY_BUDGET = LIVE_REP_LIMITS.max_bytes - 8192

/**
 * 等模型多久：正式建置一律 JUDGE_WAIT_MS。開發模式（dev server、e2e）可以用 `?judgeWait=<毫秒>` 改（1–10000），
 * 讓 e2e 不靠機器快慢：機器忙時第 1 下光是編 JPEG、送出去就超過 1.5 秒（ROY-793，#127 審查 P2-1）。
 */
export function judgeWaitMs(param: string | null, dev: boolean): number {
  const ms = dev && param ? Number(param) : NaN
  return Number.isFinite(ms) && ms >= 1 && ms <= REQUEST_TIMEOUT_MS ? ms : JUDGE_WAIT_MS
}

/** 關鍵幀從哪裡畫：鏡頭和範例片畫 `<video>`；重播骨架點（開發、e2e）沒有影片，畫骨架。 */
export type JudgeMedia = { kind: 'video'; video: HTMLVideoElement } | { kind: 'skeleton'; size: () => { w: number; h: number } | null }

export type JudgeSnapshot = {
  /** 這一下結算時會不會問模型（同意了、這組沒遇到 404、這個動作有規則可送） */
  active: boolean
  /** 目前這組拿過 200 的話是這組的 set_key（AI 流程紀錄的連結用）；還沒有是 null */
  logSetKey: string | null
  /** 上一組（剛結束那組）拿過 200 的話是它的 set_key（連結寫「上一組」）；沒有是 null */
  prevLogSetKey: string | null
}

/** 每組一個 UUID v4；沒有 crypto.randomUUID（非 https 的區網網址）時用 getRandomValues 自己組。 */
export function newSetKey(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 0x0f) | 0x40
  b[8] = (b[8] & 0x3f) | 0x80
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}

/** 重播骨架點的關鍵幀：深色底畫骨架（沒有影片可畫）。 */
function skeletonDraw(p: NonNullable<PoseFrame['p']>): Draw {
  return (ctx, w, h) => {
    ctx.fillStyle = '#1f2937'
    ctx.fillRect(0, 0, w, h)
    ctx.strokeStyle = '#f8fafc'
    ctx.fillStyle = '#facc15'
    ctx.lineWidth = Math.max(2, w / 160)
    ctx.lineCap = 'round'
    const seen = (i: number) => (p[i] && p[i][2] >= 0.5 ? p[i] : null)
    for (const [a, b] of BONES.mediapipe33) {
      const [pa, pb] = [seen(a), seen(b)]
      if (!pa || !pb) continue
      ctx.beginPath()
      ctx.moveTo(pa[0] * w, pa[1] * h)
      ctx.lineTo(pb[0] * w, pb[1] * h)
      ctx.stroke()
    }
    for (let i = 0; i < p.length; i++) {
      const q = seen(i)
      if (!q) continue
      ctx.beginPath()
      ctx.arc(q[0] * w, q[1] * h, ctx.lineWidth, 0, Math.PI * 2)
      ctx.fill()
    }
  }
}

export class RepJudge {
  private readonly exercise: ExerciseId
  private readonly waitMs: number
  private readonly usePeak: boolean
  private readonly ring = new FrameRing()
  /** 這組送過 peak、還沒結算的那幾下：第幾下 → 送 peak 時的 set_key、peak 請求的結果 */
  private peaks = new Map<number, { setKey: string; done: Promise<PeakOutcome> }>()
  private setKey = newSetKey()
  /** 上一組的 set_key：它晚到的 200 算進「上一組」的連結 */
  private prevSetKey: string | null = null
  private consent = false
  /** 這組遇過 404（端點沒開） */
  private off = false
  private media: JudgeMedia | null = null
  private logSetKey: string | null = null
  private prevLogSetKey: string | null = null
  /** 這組結算過至少一下（問不問模型都算）；一下都沒有的不算一組（newSet） */
  private hadRep = false
  private disposed = false
  private readonly inflight = new Set<AbortController>()
  private snap: JudgeSnapshot = { active: false, logSetKey: null, prevLogSetKey: null }
  private readonly listeners = new Set<() => void>()

  /** waitMs：等模型多久（見 judgeWaitMs），預設 1.5 秒；peak：到位就先送（見 peakOn），預設開。 */
  constructor(exercise: ExerciseId, opts: { waitMs?: number; peak?: boolean } = {}) {
    this.exercise = exercise
    this.waitMs = opts.waitMs ?? JUDGE_WAIT_MS
    this.usePeak = opts.peak ?? true
  }

  get active(): boolean {
    return this.consent && !this.off && !this.disposed && hasBackendRules(this.exercise)
  }

  /** 同意送雲端與否；不同意就丟掉留著的候選幀。 */
  setConsent(on: boolean) {
    this.consent = on
    if (!on) this.ring.clear()
    this.emit()
  }

  /** 換來源（鏡頭、範例片、重播）：之前留的候選幀不能用了。 */
  setMedia(media: JudgeMedia | null) {
    this.media = media
    this.ring.clear()
  }

  /**
   * 下一組（這組結束、重新開始、換來源）：新的 set_key，404 重新試一次。
   * AI 流程紀錄的連結：「上一組」一律是剛結束這組——拿過 200 就是它，沒拿過就沒有連結（ROY-794，#129 審查 P2-3：
   * 以前沒拿過就留著原本的，A 組 200、B 組沒有、換到 C 組時「上一組」其實指向 A）。它晚到的 200 之後照樣補上（gotLog）。
   * 一下都沒結算的那段不算一組（同 session：0 下不交、閒著就丟掉）：例如一組做完自動開了新的一段，
   * 接著按「重新開始」或換來源，面板還在顯示剛做完那組，「上一組」還是它。
   */
  newSet() {
    if (this.hadRep) [this.prevSetKey, this.prevLogSetKey] = [this.setKey, this.logSetKey]
    this.hadRep = false
    this.logSetKey = null
    this.setKey = newSetKey()
    this.off = false
    this.peaks.clear()
    this.ring.clear()
    this.emit()
  }

  /**
   * session 每收一幀（時間是這組的時間）呼叫：同意了才留候選幀。
   * phase：最近一次重算的階段。在起點或看不到（resting）、而且上一下結算後沒動過，候選幀只留最近 1.5 秒（FrameRing 判斷）。
   */
  capture(f: PoseFrame, phase: PhaseKey | null = null) {
    if (!this.active || !this.media) return
    const resting = phase === null || phase === EXERCISES[this.exercise].phases[3]
    if (this.media.kind === 'video') {
      const v = this.media.video
      if (v.readyState < 2 || !v.videoWidth || !v.videoHeight) return
      this.ring.push(f.t, { w: v.videoWidth, h: v.videoHeight }, (ctx, w, h) => ctx.drawImage(v, 0, 0, w, h), resting)
    } else {
      const size = this.media.size()
      if (size && f.p) this.ring.push(f.t, size, skeletonDraw(f.p), resting)
    }
  }

  /**
   * 第 n 下過了到位（ROY-796 B）：挑已經有的關鍵幀送 peak，回 true＝送出去了。
   * 不送（沒同意、這組 404 過、沒有規則可送、超過每組上限、開發模式關掉、這一下已經送過、沒有 bottom 那張）回 false：
   * 這一下結算時照舊送整包。
   */
  peak(n: number, at: PeakAt): boolean {
    if (!this.usePeak || !this.active || n > LIVE_REP_LIMITS.per_set || n > LIVE_REP_LIMITS.max_rep || this.peaks.has(n)) return false
    const picked = this.ring.take(peakKeyframeTimes(this.exercise, at))
    if (!picked.has('bottom')) {
      picked.release()
      return false
    }
    const setKey = this.setKey
    this.timeline(setKey, n, { peakAt: performance.now(), topToPeakMs: Math.round((at.now - at.top) * 1000) })
    this.peaks.set(n, { setKey, done: this.sendPeak(setKey, n, picked) })
    return true
  }

  /**
   * 結算了第 n 下：送出去，回一個最多 waitMs（1.5 秒，從現在起算）就有結果的 Promise（模型的看法，或 null＝只看規則）。
   * 送過 peak 的那一下：等 peak 的請求有結果才送 final；沒送 peak 的送整包（不給 phase）。
   * 不問（沒同意、這組 404 過、沒有規則可送、超過每組上限、整包沒有 bottom 那張）回 null：這一下馬上照規則。
   */
  ask(n: number, rep: Rep): Promise<ModelRep | null> | null {
    this.hadRep = true
    if (!this.active || n > LIVE_REP_LIMITS.per_set || n > LIVE_REP_LIMITS.max_rep) return null
    const rules = repRules(this.exercise, rep)
    if (rules.length === 0) return null
    const setKey = this.setKey
    const peak = this.peaks.get(n)
    let answer: Promise<ModelRep | null>
    this.timeline(setKey, n, { settleAt: performance.now() })
    if (peak && peak.setKey === setKey) {
      this.peaks.delete(n)
      this.ring.settled(rep.end)
      answer = peak.done.then((outcome) => (outcome === 'off' || this.disposed ? null : this.sendFinal(setKey, n, rules)))
    } else {
      const picked = this.ring.take(keyframeTimes(this.exercise, rep))
      if (!picked.has('bottom')) {
        picked.release()
        return null
      }
      this.timeline(setKey, n, { whole: true })
      answer = this.sendWhole(setKey, n, rules, picked)
    }
    let timer: ReturnType<typeof setTimeout> | undefined
    const late = new Promise<null>((ok) => (timer = setTimeout(() => ok(null), this.waitMs)))
    return Promise.race([answer, late]).finally(() => clearTimeout(timer))
  }

  /** 頁面掛上（React StrictMode 開發時會掛、卸、再掛一次，所以卸下後要能再開）。 */
  open() {
    this.disposed = false
    this.emit()
  }

  /** 離開頁面、換動作：還在路上的請求取消，之後不再做事（直到再 open）。 */
  dispose() {
    this.disposed = true
    for (const c of this.inflight) c.abort()
    this.inflight.clear()
    this.peaks.clear()
    this.ring.clear()
    this.emit()
  }

  readonly subscribe = (fn: () => void) => {
    this.listeners.add(fn)
    return () => void this.listeners.delete(fn)
  }
  readonly getSnapshot = () => this.snap

  /**
   * 送一次 `POST /api/live/reps`：meta＋關鍵幀（picked，final 沒有圖），回 200 的 JSON 或狀態碼。
   * 連不上、取消、回應不是 JSON、編不出 bottom 那張回 null（呼叫端當作沒結果：這一下只看規則，畫面不顯示錯誤）。
   * 404＝端點沒開：這組不再送。
   */
  private async post(setKey: string, meta: Record<string, unknown>, picked: Picked | null, mark: (at: number) => void): Promise<{ status: number; body: unknown } | null> {
    const ctl = new AbortController()
    this.inflight.add(ctl)
    const timer = setTimeout(() => ctl.abort(), REQUEST_TIMEOUT_MS)
    try {
      const images = picked ? await picked.encode() : {}
      if ((picked && !images.bottom) || this.disposed) return null
      const json = JSON.stringify(meta)
      const form = new FormData()
      form.append('meta', json)
      let total = new Blob([json]).size
      for (const role of KEYFRAME_ROLES) {
        const blob = images[role]
        if (!blob || total + blob.size > BODY_BUDGET) continue
        form.append(role, blob, `${role}.jpg`)
        total += blob.size
      }
      const source = currentSource()
      mark(performance.now())
      const res = await (source.fetch ?? fetch)(source.base() + LIVE_REPS_PATH, {
        method: 'POST',
        headers: { Accept: 'application/json', ...source.headers() },
        body: form,
        signal: ctl.signal,
      })
      if (res.status === 404 && setKey === this.setKey) {
        this.off = true
        this.peaks.clear()
        this.ring.clear()
        this.emit()
      }
      return { status: res.status, body: res.status === 200 ? await res.json() : null }
    } catch {
      return null
    } finally {
      clearTimeout(timer)
      this.inflight.delete(ctl)
    }
  }

  /** peak（ROY-796 B）：只問模型，200 合合約就算這組拿過 200（後端寫了 judge 那一列）。 */
  private async sendPeak(setKey: string, n: number, picked: Picked): Promise<PeakOutcome> {
    const res = await this.post(setKey, { set_key: setKey, exercise: this.exercise, rep: n, view: null, phase: 'peak' }, picked, (at) => this.timeline(setKey, n, { peakSentAt: at }))
    this.timeline(setKey, n, { peakDoneAt: performance.now(), peakStatus: res?.status ?? 'error' })
    if (res?.status === 404) return 'off'
    const parsed = res?.status === 200 ? LiveRepPeak.safeParse(res.body) : null
    if (!parsed?.success || parsed.data.set_key !== setKey.toLowerCase() || parsed.data.rep !== n) return 'fail'
    this.gotLog(setKey)
    return 'ok'
  }

  /** final（ROY-796 B）：只帶 meta 和最終規則，後端拿 peak 的模型結果查核。 */
  private sendFinal(setKey: string, n: number, rules: RepRule[]): Promise<ModelRep | null> {
    return this.result(setKey, n, { set_key: setKey, exercise: this.exercise, rep: n, view: null, phase: 'final', rules }, null)
  }

  /** 整包（不給 phase，ROY-781）：這一下沒送 peak 時。 */
  private sendWhole(setKey: string, n: number, rules: RepRule[], picked: Picked): Promise<ModelRep | null> {
    return this.result(setKey, n, { set_key: setKey, exercise: this.exercise, rep: n, view: null, rules }, picked)
  }

  /** 送 final 或整包，回 LiveRepResult 換成的每一項看法；模型判不了、不合合約、不是 200 回 null。 */
  private async result(setKey: string, n: number, meta: Record<string, unknown>, picked: Picked | null): Promise<ModelRep | null> {
    const res = await this.post(setKey, meta, picked, (at) => this.timeline(setKey, n, { finalSentAt: at }))
    this.timeline(setKey, n, { finalDoneAt: performance.now(), finalStatus: res?.status ?? 'error' })
    if (res?.status !== 200) return null
    const parsed = LiveRepResult.safeParse(res.body)
    if (!parsed.success || parsed.data.set_key !== setKey.toLowerCase() || parsed.data.rep !== n) return null
    this.gotLog(setKey)
    return modelRep(this.exercise, parsed.data)
  }

  /** 開發模式：記下這一下的時間線（window.__gcJudgeTimeline）。 */
  private timeline(setKey: string, n: number, patch: Partial<JudgeTimeline>) {
    if (!import.meta.env.DEV) return
    let row = judgeTimeline.find((r) => r.setKey === setKey && r.n === n)
    if (!row) judgeTimeline.push((row = { setKey, n }))
    Object.assign(row, patch)
    ;(globalThis as unknown as { __gcJudgeTimeline?: JudgeTimeline[] }).__gcJudgeTimeline = judgeTimeline
  }

  /** 這組拿到 200：目前這組→這組的連結；上一組晚到的→上一組的連結；更早的不管。 */
  private gotLog(setKey: string) {
    if (this.disposed) return
    if (setKey === this.setKey) this.logSetKey = setKey
    else if (setKey === this.prevSetKey) this.prevLogSetKey = setKey
    this.emit()
  }

  private emit() {
    const next: JudgeSnapshot = { active: this.active, logSetKey: this.logSetKey, prevLogSetKey: this.prevLogSetKey }
    if (next.active === this.snap.active && next.logSetKey === this.snap.logSetKey && next.prevLogSetKey === this.snap.prevLogSetKey) return
    this.snap = next
    for (const fn of [...this.listeners]) fn()
  }
}
