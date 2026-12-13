/**
 * 伺服器串流的連線：開鏡頭 → 建場次 → WebSocket 送 JPEG、收 LiveEvent → 停止。照 C1f 的 WebSocket 流程
 * （`contracts/api.md` §7「WebSocket（備援）」、`contracts/src/live.ts`），Pi 送畫面也是這一套。
 *
 * - HTTP：`POST /api/live/sessions`（帶示範碼）、`DELETE /api/live/sessions/{live_id}`（只認 live_id，不帶示範碼）。
 *   建場次的 body 帶按下開始那一刻的介面語言（`lang`），後端產報告照它寫，和上傳一樣（PM 第 3 輪第 1 項）。
 *   後端網址與示範碼照 api client 的讀法：`currentSource()` 的 base()、headers()（設定頁的 apiBase、accessCode）。
 *   即時端點不在合約的 `endpoints`（`liveEndpoints` 另列），所以不經 `api.post`；回應照樣用合約的 schema 驗。
 * - 上行：一則二進位＝一張 JPEG（canvas.toBlob，長邊 480、每秒約 10 張）；文字＝LiveControl（ping、end_set）。
 *   收到 hello 才開始送；上一張還沒編完、或送出佇列積太多就跳過這一張（不排隊，送最新的）。
 * - 下行：一則一個 LiveEvent，照合約驗過才疊進畫面（`state.ts`）；不合的只記數。
 * - 斷線：關閉碼 1000、4404、4409 或收過 closed 就不重連；其他（1006、1009、1011、4408…）每 RETRY_MS 重連，
 *   最多 MAX_RETRIES 次（後端 GC_LIVE_RESUME_SEC 預設 30 秒內可續接）。每 PING_MS 送 ping；SILENCE_MS 沒收到任何事件當斷線。
 */
import type { z } from 'zod'
import { ErrorResponse } from '@contracts/common'
import { LiveEvent, LiveSession, type LiveSessionCreate } from '@contracts/live'
import { TIMEOUT_MS } from '@/lib/api/client'
import { ApiError, ContractError, issuePath } from '@/lib/api/errors'
import { currentSource, type Source } from '@/lib/api/source'
import { cameraErrorKind, type CameraErrorKind } from '@/lib/camera/camera'
import { getSetting } from '@/lib/settings'
import { INITIAL, reduce, type StreamState } from './state'

export const FPS = 10
/** 合約建議長邊 480。 */
export const LONG_SIDE = 480
export const JPEG_QUALITY = 0.7
/** 送出佇列超過這麼多位元組就跳過這一張（網路跟不上時不越積越多）。 */
export const MAX_BUFFERED = 512 * 1024
export const PING_MS = 10_000
export const SILENCE_MS = 30_000
export const RETRY_MS = 1_500
export const MAX_RETRIES = 5
/** 不要重連的關閉碼（C1f 的 WS_CLOSE_CODES）。 */
const FINAL_CODES = new Set([1000, 4404, 4409])

/** 前鏡頭（人看著螢幕）、不收音；送出前再縮到長邊 480。 */
export const CAMERA_CONSTRAINTS = {
  audio: false,
  video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } },
} as const satisfies MediaStreamConstraints

/** 事件以外、畫面要講的問題。 */
export type Problem =
  | { kind: 'camera'; camera: CameraErrorKind }
  /** 建場次失敗：code 是合約的錯誤代碼（unauthorized、bad_request…）或 unreachable、contract */
  | { kind: 'http'; code: string; status: number | null }
  /** WebSocket 關了、沒收到 closed：gone＝4404、replaced＝4409、lost＝其他（重連用完） */
  | { kind: 'ws'; reason: 'gone' | 'replaced' | 'lost' }

export type StreamSnapshot = StreamState & {
  problem: Problem | null
  /** 已送出幾張 JPEG。 */
  sent: number
  /** 收到不合合約的訊息幾則。 */
  invalid: number
  /** 第幾次重連（0＝沒在重連）。 */
  retry: number
  /** 鏡頭的串流（畫面接到 video 上）。 */
  camera: MediaStream | null
}

/** `<base>/api/live/ws?live_id=<id>`；base 是空字串（同源）時用頁面的位址。http → ws、https → wss。 */
export function wsUrl(base: string, liveId: string, page: { protocol: string; host: string }): string {
  const u = new URL(base || `${page.protocol}//${page.host}`)
  u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:'
  u.pathname = `${u.pathname.replace(/\/+$/, '')}/api/live/ws`
  u.search = new URLSearchParams({ live_id: liveId }).toString()
  return u.toString()
}

/** 建立／結束場次。失敗丟 ApiError（代碼照合約；連不上是 unreachable）或 ContractError。 */
async function liveCall(source: Source, method: 'POST' | 'DELETE', path: string, body?: unknown): Promise<z.output<typeof LiveSession>> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  // 建場次要示範碼；其他只認 live_id、不帶 Authorization（C1f「驗證」）
  if (method === 'POST') Object.assign(headers, source.headers())
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const url = source.base() + path
  let res: Response
  try {
    res = await (source.fetch ?? fetch)(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(TIMEOUT_MS) })
  } catch (cause) {
    throw new ApiError('unreachable', `連不上：${method} ${url}（${source.mode}）`, null, { cause })
  }
  const text = await res.text()
  let data: unknown
  try {
    data = JSON.parse(text)
  } catch {
    data = undefined
  }
  if (!res.ok) {
    const err = ErrorResponse.safeParse(data)
    if (err.success) throw new ApiError(err.data.error.code, err.data.error.message, res.status)
    throw new ApiError(`http_${res.status}`, `HTTP ${res.status}`, res.status)
  }
  const parsed = LiveSession.safeParse(data)
  if (!parsed.success) throw new ContractError('LiveSession', parsed.error.issues.map((i) => `${issuePath(i.path)}: ${i.message}`))
  return parsed.data
}

function httpProblem(error: unknown): Problem {
  if (error instanceof ApiError) return { kind: 'http', code: error.code, status: error.status }
  if (error instanceof ContractError) return { kind: 'http', code: 'contract', status: null }
  return { kind: 'http', code: 'unknown', status: null }
}

export type ConnectionOptions = { exercise: string; userId: string }

/** 一個頁面一個：按開始建一場，停止後可以再開始（新的一場）。給 useSyncExternalStore 用。 */
export class StreamConnection {
  private snap: StreamSnapshot = { ...INITIAL, problem: null, sent: 0, invalid: 0, retry: 0, camera: null }
  private listeners = new Set<() => void>()
  private ws: WebSocket | null = null
  private source: Source | null = null
  private liveId: string | null = null
  /** 每次開始、停止加 1：等待中的步驟回來時對不上就不再往下做。 */
  private gen = 0
  private timers: ReturnType<typeof setInterval>[] = []
  private retryTimer: ReturnType<typeof setTimeout> | undefined
  private lastMessageAt = 0
  private encoding = false
  private canvas: HTMLCanvasElement | null = null
  /** 顯示鏡頭的 video（Stage 的那個，用 setVideo 接上）；取幀也從它取。 */
  private video: HTMLVideoElement | null = null
  private readonly opts: ConnectionOptions

  constructor(opts: ConnectionOptions) {
    this.opts = opts
  }

  subscribe = (cb: () => void) => {
    this.listeners.add(cb)
    return () => {
      this.listeners.delete(cb)
    }
  }

  getSnapshot = () => this.snap

  /** 給 Stage 的 videoRef（callback ref）。 */
  setVideo = (video: HTMLVideoElement | null) => {
    this.video = video
  }

  private set(patch: Partial<StreamSnapshot>) {
    this.snap = { ...this.snap, ...patch }
    for (const cb of [...this.listeners]) cb()
  }

  /** 開鏡頭 → 建場次 → 開 WebSocket。鏡頭或建場次失敗：寫進 problem、回到 idle。 */
  async start() {
    const gen = ++this.gen
    this.teardown()
    this.liveId = null
    this.set({ ...INITIAL, status: 'connecting', problem: null, sent: 0, invalid: 0, retry: 0, camera: null })
    let camera: MediaStream
    try {
      const media = globalThis.navigator?.mediaDevices
      if (typeof media?.getUserMedia !== 'function') throw new TypeError('getUserMedia is not available')
      camera = await media.getUserMedia(CAMERA_CONSTRAINTS)
    } catch (error) {
      if (gen === this.gen) this.set({ status: 'idle', problem: { kind: 'camera', camera: cameraErrorKind(error) } })
      return
    }
    if (gen !== this.gen) return stopTracks(camera)
    this.attachCamera(camera)

    this.source = currentSource()
    try {
      const body: z.input<typeof LiveSessionCreate> = { exercise: this.opts.exercise, user_id: this.opts.userId, lang: getSetting('lang') }
      const session = await liveCall(this.source, 'POST', '/api/live/sessions', body)
      if (gen !== this.gen) {
        void this.remove(session.live_id)
        return
      }
      this.liveId = session.live_id
    } catch (error) {
      if (gen !== this.gen) return
      this.teardown()
      this.set({ status: 'idle', problem: httpProblem(error) })
      return
    }
    addEventListener('pagehide', this.onPageHide)
    this.timers.push(
      setInterval(this.sendFrame, 1000 / FPS),
      setInterval(this.heartbeat, PING_MS),
    )
    this.openSocket()
  }

  /** 結束這一組（後端照 end_set 收尾，重複送只算一次）。 */
  endSet() {
    this.sendText({ type: 'end_set' })
  }

  /** 停止：DELETE 這一場（等後端送完 set_end、closed），然後關連線、關鏡頭。 */
  async stop() {
    const gen = ++this.gen
    const id = this.liveId
    if (id && this.snap.status !== 'closed') await this.remove(id)
    if (gen !== this.gen) return
    this.teardown()
    // 還沒建好場次就按停止：回到還沒開始
    if (!id) this.set({ status: 'idle', kp: null, retry: 0 })
    else this.set({ status: 'closed', closed: this.snap.closed ?? 'stopped', kp: null, retry: 0 })
  }

  /** 頁面卸載：不等回應，DELETE 交給瀏覽器送完（keepalive）。 */
  dispose() {
    this.gen++
    if (this.liveId && this.snap.status !== 'closed') void this.remove(this.liveId, true)
    this.teardown()
  }

  private async remove(liveId: string, keepalive = false) {
    const source = this.source ?? currentSource()
    const path = `/api/live/sessions/${encodeURIComponent(liveId)}`
    if (keepalive) {
      void (source.fetch ?? fetch)(source.base() + path, { method: 'DELETE', keepalive: true }).catch(() => {})
      return
    }
    try {
      await liveCall(source, 'DELETE', path)
    } catch {
      // 404：那一場已經結束（閒置、被取代）；連不上：後端閒置後自己會關。都照樣在這邊收掉。
    }
  }

  private onPageHide = () => {
    if (this.liveId && this.snap.status !== 'closed') void this.remove(this.liveId, true)
  }

  private attachCamera(camera: MediaStream) {
    const video = this.video
    if (video) {
      Object.assign(video, { muted: true, playsInline: true })
      video.srcObject = camera
      void video.play().catch(() => {})
    }
    for (const track of camera.getVideoTracks())
      track.addEventListener('ended', () => {
        // 鏡頭被系統收回（別的 App 搶走、拔掉）：這一場停掉，畫面講原因
        if (this.snap.camera !== camera) return
        void this.stop().then(() => this.set({ problem: { kind: 'camera', camera: 'busy' } }))
      })
    this.set({ camera })
  }

  private openSocket() {
    if (!this.liveId || !this.source) return
    const ws = new WebSocket(wsUrl(this.source.base(), this.liveId, location))
    ws.binaryType = 'arraybuffer'
    this.ws = ws
    this.lastMessageAt = Date.now()
    ws.onmessage = (m) => {
      if (ws !== this.ws) return
      this.lastMessageAt = Date.now()
      this.onEvent(m.data)
    }
    ws.onclose = (e) => {
      if (ws === this.ws) this.onSocketClosed(e.code)
    }
  }

  private onEvent(data: unknown) {
    let raw: unknown
    try {
      raw = typeof data === 'string' ? JSON.parse(data) : undefined
    } catch {
      raw = undefined
    }
    const parsed = LiveEvent.safeParse(raw)
    if (!parsed.success) {
      console.warn('[stream] 不合合約的事件', parsed.error.issues.slice(0, 3))
      this.set({ invalid: this.snap.invalid + 1 })
      return
    }
    const ev = parsed.data
    const next = reduce(this.snap, ev)
    this.set({ ...next, retry: ev.type === 'hello' ? 0 : this.snap.retry })
    if (ev.type === 'closed') this.teardown()
  }

  private onSocketClosed(code: number) {
    this.ws = null
    if (this.snap.status === 'closed' || this.snap.status === 'idle') return
    if (FINAL_CODES.has(code)) {
      this.teardown()
      this.set({ status: 'closed', kp: null, problem: code === 1000 ? null : { kind: 'ws', reason: code === 4404 ? 'gone' : 'replaced' } })
      return
    }
    this.reconnect()
  }

  /** 斷線：每 RETRY_MS 重連，最多 MAX_RETRIES 次；用完就停（鏡頭也關）。 */
  private reconnect() {
    clearTimeout(this.retryTimer)
    if (this.snap.retry >= MAX_RETRIES) {
      const id = this.liveId
      this.teardown()
      this.set({ status: 'closed', kp: null, retry: 0, problem: { kind: 'ws', reason: 'lost' } })
      if (id) void this.remove(id, true)
      return
    }
    this.set({ status: 'disconnected', retry: this.snap.retry + 1 })
    this.retryTimer = setTimeout(() => this.openSocket(), RETRY_MS)
  }

  private heartbeat = () => {
    const ws = this.ws
    if (!ws || ws.readyState !== WebSocket.OPEN) return
    if (Date.now() - this.lastMessageAt > SILENCE_MS) {
      // 30 秒什麼都沒收到：當斷線、重連（C1f「心跳」）
      this.ws = null
      ws.close(4000, 'no events')
      this.reconnect()
      return
    }
    this.sendText({ type: 'ping', t_client: Date.now() })
  }

  private sendText(msg: unknown) {
    const ws = this.ws
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg))
  }

  /** 取一張送出去：收到 hello 之後才送；上一張還在編、或佇列太多就跳過。 */
  private sendFrame = () => {
    const ws = this.ws
    const video = this.video
    if (!ws || ws.readyState !== WebSocket.OPEN || this.encoding) return
    if (this.snap.status !== 'live' && this.snap.status !== 'stalled') return
    if (ws.bufferedAmount > MAX_BUFFERED || !video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return
    const scale = Math.min(1, LONG_SIDE / Math.max(video.videoWidth, video.videoHeight))
    const canvas = (this.canvas ??= document.createElement('canvas'))
    canvas.width = Math.round(video.videoWidth * scale)
    canvas.height = Math.round(video.videoHeight * scale)
    canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height)
    this.encoding = true
    canvas.toBlob(
      (blob) => {
        this.encoding = false
        if (!blob || ws !== this.ws || ws.readyState !== WebSocket.OPEN) return
        ws.send(blob)
        this.set({ sent: this.snap.sent + 1 })
      },
      'image/jpeg',
      JPEG_QUALITY,
    )
  }

  /** 收掉連線、計時器、鏡頭（可以重複呼叫）。畫面狀態由呼叫端改。 */
  private teardown() {
    for (const t of this.timers) clearInterval(t)
    this.timers = []
    clearTimeout(this.retryTimer)
    removeEventListener('pagehide', this.onPageHide)
    const ws = this.ws
    this.ws = null
    if (ws && ws.readyState <= WebSocket.OPEN) ws.close(1000)
    const video = this.video
    if (video && video.srcObject === this.snap.camera) video.srcObject = null
    if (this.snap.camera) {
      stopTracks(this.snap.camera)
      this.set({ camera: null })
    }
  }
}

function stopTracks(stream: MediaStream) {
  for (const track of stream.getTracks()) track.stop()
}
