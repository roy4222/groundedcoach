import { DATA_CHANNEL_LABEL, RtcAnswer, type LiveControl, type RtcOffer } from '@contracts/live'
import type { z } from 'zod'
import { ensureUserId } from '@/app/user'
import { ApiError } from '@/lib/api/errors'
import { currentSource } from '@/lib/api/source'
import { LiveEventSchema, type FeedEvent } from '../protocol'
import type { LiveTransport, TransportDef, TransportOptions, TransportStats } from './index'

/**
 * WebRTC 傳輸（即時主路線），照 C1f（`contracts/api.md` 的「即時」一節）：
 * 1. `POST /api/live/sessions {exercise, user_id}`（示範碼）→ `live_id`
 * 2. `GET /api/live/rtc/ice`（示範碼）→ `iceServers`，原樣交給 RTCPeerConnection
 * 3. 先建資料通道 `gc-events`，再加鏡頭軌（只送、不收音），建 offer，**等 ICE 收集完**（不 trickle）
 * 4. `POST /api/live/rtc/offer {live_id, type, sdp, rotate}` → answer（rotate 填 null：瀏覽器送出的畫面已經轉正；
 *    offer、answer、ping 的形狀都用 `contracts/src/live.ts` 的型別與 schema）
 * 5. 事件一則一個 JSON 從 `gc-events` 進來；每 10 秒送 `ping`；30 秒什麼都沒收到算斷線
 * 6. 斷線（連線 failed、disconnected 超過 DISCONNECT_GRACE_MS、資料通道關了、沒回話）：送 `link_lost`，
 *    用同一個 `live_id` 重送 offer 續接（後端 hello 的 resumed 是 true，次數延續）
 * 7. 停止：關連線並 `DELETE /api/live/sessions/{live_id}`；切到背景（`stop('suspend')`）只關連線、場次留著
 * 影像：640×480、每秒 15 張、碼率上限約 1.5 Mbps。
 */
export { DATA_CHANNEL_LABEL }
export const PING_MS = 10_000
export const SILENCE_LIMIT_MS = 30_000
/** 等 ICE 收集完最多等多久；到了就送已經收集到的（至少要有一個候選位址） */
export const ICE_GATHER_MS = 2_000
/** 開始連線到收到 hello 最多等多久（打洞、DTLS、第一個關鍵幀），超過就重來 */
export const CONNECT_TIMEOUT_MS = 15_000
/** 連線 disconnected 之後等它自己恢復多久，超過才算斷線 */
export const DISCONNECT_GRACE_MS = 2_000
/**
 * 連上之後超過這麼久收不到後端任何封包（RTCP、資料通道）就算斷線。後端在收影像時一兩秒就會回 RTCP，
 * 這比瀏覽器自己判 disconnected、或 C1f 的 30 秒沒訊息都快；後端停住時畫面才會及時顯示重連中。
 */
export const RECEIVE_STALL_MS = 3_000
/** HTTP 請求逾時（後端卡住時不要一直等） */
export const REQUEST_TIMEOUT_MS = 8_000
export const VIDEO = { width: 640, height: 480, frameRate: 15, maxBitrate: 1_500_000 } as const
const RETRY_MS = [500, 1000, 2000]
const STATS_POLL_MS = 1000

export type LiveApi = {
  /** 網址前綴；空字串＝同源 */
  base: string
  /** 要示範碼的端點帶的標頭（建立場次、拿 ICE） */
  headers: Record<string, string>
  fetch?: typeof fetch
}

/**
 * 同一組（LivePage 按一次開始）建出來的傳輸共用的狀態：切背景再回來用同一個 live_id 續接；
 * `ws`＝這一組已經退回 WebSocket（自動挑選的傳輸回前景時直接走 WebSocket，不再等 WebRTC）。
 */
export type SessionSlot = { liveId: string | null; ws?: boolean }
const slots = new WeakMap<TransportOptions, SessionSlot>()

/** 同一個 opts（同一組）拿到同一個 slot。 */
export function slotFor(opts: TransportOptions): SessionSlot {
  let slot = slots.get(opts)
  if (!slot) slots.set(opts, (slot = { liveId: null }))
  return slot
}

/** 重試也沒用的錯（場次不在、通行碼錯、ICE 設定壞掉、沒有鏡頭）：不再重連。 */
export function isFatal(error: unknown): error is ApiError {
  if (!(error instanceof ApiError)) return false
  if (error.code === 'no_video' || error.code === 'bad_ice_config') return true
  const s = error.status
  return s !== null && s >= 400 && s < 500 && s !== 408 && s !== 429
}

function apiUrl(api: LiveApi, path: string): string {
  return `${api.base.replace(/\/+$/, '')}${path}`
}

/** 外面的 signal 或逾時，哪個先到就中止（不用 AbortSignal.any：iOS 17.4 以前沒有）。 */
function withTimeout(outer: AbortSignal | undefined, ms: number) {
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(new DOMException('request timed out', 'TimeoutError')), ms)
  const onAbort = () => ctrl.abort(outer?.reason)
  if (outer?.aborted) ctrl.abort(outer.reason)
  else outer?.addEventListener('abort', onAbort, { once: true })
  return {
    signal: ctrl.signal,
    done: () => {
      clearTimeout(timer)
      outer?.removeEventListener('abort', onAbort)
    },
  }
}

async function request(api: LiveApi, method: string, path: string, init: { body?: unknown; auth?: boolean; signal?: AbortSignal } = {}) {
  const headers: Record<string, string> = { ...(init.auth ? api.headers : {}) }
  if (init.body !== undefined) headers['Content-Type'] = 'application/json'
  const { signal, done } = withTimeout(init.signal, REQUEST_TIMEOUT_MS)
  try {
    let res: Response
    try {
      res = await (api.fetch ?? fetch)(apiUrl(api, path), {
        method,
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
        signal,
      })
    } catch (error) {
      throw new ApiError('unreachable', `${method} ${path}: ${String(error)}`, null, { cause: error })
    }
    const data: unknown = await res.json().catch(() => null)
    if (!res.ok) {
      const err = (data as { error?: { code?: unknown; message?: unknown } } | null)?.error
      const code = typeof err?.code === 'string' ? err.code : 'http_error'
      const detail = typeof err?.message === 'string' ? ` ${err.message}` : ''
      throw new ApiError(code, `${method} ${path}: ${res.status}${detail}`, res.status)
    }
    return data
  } finally {
    done()
  }
}

/** 建一場即時：回 live_id。 */
export async function openSession(api: LiveApi, exercise: string, userId: string, signal?: AbortSignal): Promise<string> {
  const data = await request(api, 'POST', '/api/live/sessions', { body: { exercise, user_id: userId }, auth: true, signal })
  const liveId = (data as { live_id?: unknown } | null)?.live_id
  if (typeof liveId !== 'string' || !liveId) throw new ApiError('bad_response', 'POST /api/live/sessions: no live_id')
  return liveId
}

/** 結束一場（送出就不管結果；keepalive：頁面關掉時也送得出去）。 */
export function closeSession(api: LiveApi, liveId: string): void {
  ;(api.fetch ?? fetch)(apiUrl(api, `/api/live/sessions/${encodeURIComponent(liveId)}`), {
    method: 'DELETE',
    keepalive: true,
  }).catch(() => {})
}

/** ICE 伺服器清單：只取 RTCIceServer 認得的欄位（後端多給的欄位不讓連線失敗）。 */
export function parseIceServers(data: unknown): RTCIceServer[] {
  const list = (data as { iceServers?: unknown } | null)?.iceServers
  if (!Array.isArray(list)) throw new ApiError('bad_response', 'GET /api/live/rtc/ice: no iceServers')
  return list.flatMap((s: { urls?: unknown; username?: unknown; credential?: unknown } | null) => {
    const raw = typeof s?.urls === 'string' ? [s.urls] : Array.isArray(s?.urls) ? s.urls : []
    const urls = raw.filter((u): u is string => typeof u === 'string')
    if (!s || urls.length === 0) return []
    const server: RTCIceServer = { urls }
    if (typeof s.username === 'string') server.username = s.username
    if (typeof s.credential === 'string') server.credential = s.credential
    return [server]
  })
}

export function hasCandidate(sdp: string): boolean {
  return /(^|\n)a=candidate:/.test(sdp)
}

/** 等 ICE 收集完（complete）；最多等 ms 毫秒。 */
export function waitIceGathering(pc: RTCPeerConnection, ms: number): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer)
      pc.removeEventListener('icegatheringstatechange', check)
      resolve()
    }
    const check = () => {
      if (pc.iceGatheringState === 'complete') done()
    }
    const timer = setTimeout(done, ms)
    pc.addEventListener('icegatheringstatechange', check)
  })
}

/** 一次 getStats 裡我們要的數字。 */
export type RtcNumbers = {
  framesSent: number
  /** 相機給了、但沒送出去的張數（編碼器因為頻寬或 CPU 丟掉的） */
  framesDropped: number
  fps: number
  frameSize: TransportStats['frameSize']
  /** 選上的候選位址：relay＝經 TURN；其他＝直連 */
  path: 'direct' | 'relay' | null
  /** 這條連線從後端收到的位元組（看後端還有沒有在回話） */
  bytesReceived: number
}

export const NO_NUMBERS: Readonly<RtcNumbers> = Object.freeze({ framesSent: 0, framesDropped: 0, fps: 0, frameSize: null, path: null, bytesReceived: 0 })

type Stat = { type: string; id: string; [key: string]: unknown }

export function readStats(report: Iterable<Stat>): RtcNumbers {
  const all = [...report]
  const byId = new Map(all.map((s) => [s.id, s]))
  const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : 0)
  const transport = all.find((s) => s.type === 'transport')
  const pair =
    byId.get(String(transport?.selectedCandidatePairId)) ??
    all.find((s) => s.type === 'candidate-pair' && s.state === 'succeeded' && s.nominated === true)
  const local = pair ? byId.get(String(pair.localCandidateId)) : undefined
  const link = {
    path: local ? (local.candidateType === 'relay' ? ('relay' as const) : ('direct' as const)) : null,
    // Safari 沒有 transport 統計：改看選上的候選位址對
    bytesReceived: num(transport?.bytesReceived) || num(pair?.bytesReceived),
  }
  const out = all.find((s) => s.type === 'outbound-rtp' && s.kind === 'video')
  if (!out) return { ...NO_NUMBERS, ...link }
  const framesSent = num(out.framesSent)
  const captured = num(byId.get(String(out.mediaSourceId))?.frames)
  return {
    framesSent,
    framesDropped: Math.max(0, captured - framesSent),
    fps: num(out.framesPerSecond),
    frameSize: num(out.frameWidth) && num(out.frameHeight) ? { width: num(out.frameWidth), height: num(out.frameHeight) } : null,
    ...link,
  }
}

export type WebRtcOptions = TransportOptions & {
  api: LiveApi
  userId: string
  /** 場次放哪（同一組共用）；沒給就自己一個 */
  slot?: SessionSlot
  /** 測試換成假的 RTCPeerConnection */
  PeerConnection?: typeof RTCPeerConnection
  now?: () => number
}

/** 鏡頭軌的複本，限每秒 15 張（停止時只停複本，畫面上的預覽不受影響）。尺寸交給 addVideo 縮。 */
async function sendTrack(stream: MediaStream): Promise<MediaStreamTrack | null> {
  const source = stream.getVideoTracks()[0]
  if (!source || source.readyState === 'ended') return null
  const track = source.clone()
  await track.applyConstraints({ frameRate: { max: VIDEO.frameRate } }).catch(() => {}) // 做不到就交給 maxFramerate
  return track
}

/** 長邊縮到 640（直拍、橫拍都一樣）：照套用限制之後的實際尺寸算。 */
function addVideo(pc: RTCPeerConnection, track: MediaStreamTrack): void {
  const { width = VIDEO.width, height = VIDEO.height } = track.getSettings?.() ?? {}
  const encoding: RTCRtpEncodingParameters = {
    maxBitrate: VIDEO.maxBitrate,
    maxFramerate: VIDEO.frameRate,
    scaleResolutionDownBy: Math.max(1, Math.max(width, height) / VIDEO.width),
  }
  try {
    pc.addTransceiver(track, { direction: 'sendonly', sendEncodings: [encoding] })
  } catch {
    pc.addTrack(track) // 不收 sendEncodings 的舊瀏覽器
  }
}

export function createWebRtc(opts: WebRtcOptions): LiveTransport {
  const PC = opts.PeerConnection ?? RTCPeerConnection
  const now = opts.now ?? (() => performance.now())
  const slot = opts.slot ?? { liveId: null }
  let onEvent: (event: FeedEvent) => void = () => {}
  let stream: MediaStream | null = null
  let stopped = false
  /** 真的結束（不是切背景）：場次要刪 */
  let ended = false
  /** 斷過線、還沒收到新的 hello（接回才算一次重連） */
  let relinking = false
  /** 重連也沒用的錯發生過：不再重連（stop 照樣刪場次） */
  let dead = false
  /** 每次連線加 1；舊連線的回呼看到編號不同就不理 */
  let gen = 0
  let pc: RTCPeerConnection | null = null
  let channel: RTCDataChannel | null = null
  let track: MediaStreamTrack | null = null
  let aborter: AbortController | null = null
  let attempt = 0
  let lastHeard = 0
  let connectStarted = 0
  let hello = false
  let disconnectedSince: number | null = null
  /** 上次看到「從後端收到的位元組變多」的時間；0＝這條連線還沒看到過 */
  let heardBytesAt = 0
  let retry: ReturnType<typeof setTimeout> | null = null
  const timers: ReturnType<typeof setInterval>[] = []
  const counts = { reconnects: 0, eventsReceived: 0 }
  /** 已經關掉的連線的張數；加上目前這條的就是這個傳輸的總數 */
  const carried = { framesSent: 0, framesDropped: 0 }
  let current: RtcNumbers = { ...NO_NUMBERS }

  function teardown() {
    gen += 1
    aborter?.abort()
    aborter = null
    carried.framesSent += current.framesSent
    carried.framesDropped += current.framesDropped
    current = { ...NO_NUMBERS, path: current.path, frameSize: current.frameSize }
    if (channel) channel.onopen = channel.onmessage = channel.onclose = null
    channel?.close()
    channel = null
    if (pc) pc.onconnectionstatechange = null
    pc?.close()
    pc = null
    track?.stop()
    track = null
    hello = false
    disconnectedSince = null
    heardBytesAt = 0
  }

  function stopTimers() {
    timers.forEach(clearInterval)
    timers.length = 0
    if (retry) clearTimeout(retry)
    retry = null
  }

  function fail(error: unknown) {
    if (stopped || dead) return
    if (!isFatal(error)) return lost(error instanceof Error ? error.message : String(error))
    dead = true
    if (error.status === 404 || error.status === 410) slot.liveId = null // 場次已經不在
    teardown()
    stopTimers()
    onEvent({ type: 'error', code: `rtc_${error.code}`, message: error.message })
  }

  function lost(reason: string) {
    if (stopped || dead) return
    teardown()
    relinking = true
    onEvent({ type: 'link_lost', reason })
    if (retry) return
    const delay = RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)]
    attempt += 1
    retry = setTimeout(() => {
      retry = null
      if (!stopped && !dead) void connect()
    }, delay)
  }

  /** 結束這一場（DELETE）；只刪一次 */
  function closeIfEnded() {
    if (ended && slot.liveId) {
      closeSession(opts.api, slot.liveId)
      slot.liveId = null
    }
  }

  function onMessage(message: MessageEvent) {
    if (typeof message.data !== 'string') return
    lastHeard = now()
    let parsed
    try {
      parsed = LiveEventSchema.safeParse(JSON.parse(message.data))
    } catch {
      return
    }
    if (!parsed.success) return // 不認得的事件（例：pong）不理
    counts.eventsReceived += 1
    if (parsed.data.type === 'hello') {
      hello = true
      attempt = 0
      if (relinking) counts.reconnects += 1
      relinking = false
    }
    onEvent(parsed.data)
  }

  async function connect() {
    const my = ++gen
    const stale = () => stopped || dead || my !== gen
    const ctrl = new AbortController()
    aborter = ctrl
    connectStarted = now()
    try {
      if (!slot.liveId) {
        slot.liveId = await openSession(opts.api, opts.exercise, opts.userId, ctrl.signal)
        closeIfEnded() // 建好之前就按了停止：建好就刪
      }
      if (stale()) return
      const liveId = slot.liveId!
      const iceServers = parseIceServers(await request(opts.api, 'GET', '/api/live/rtc/ice', { auth: true, signal: ctrl.signal }))
      if (stale()) return
      let conn: RTCPeerConnection
      try {
        conn = new PC({ iceServers })
      } catch (error) {
        throw new ApiError('bad_ice_config', `RTCPeerConnection: ${String(error)}`, null, { cause: error })
      }
      pc = conn
      // 資料通道要在 createOffer 之前建，才會寫進 SDP
      const ch = conn.createDataChannel(DATA_CHANNEL_LABEL)
      channel = ch
      ch.onopen = () => {
        if (!stale()) lastHeard = now()
      }
      ch.onmessage = (message: MessageEvent) => {
        if (!stale()) onMessage(message)
      }
      ch.onclose = () => {
        if (!stale()) lost('channel_closed')
      }
      conn.onconnectionstatechange = () => {
        if (stale()) return
        const state = conn.connectionState
        if (state === 'failed' || state === 'closed') lost(`connection_${state}`)
        else if (state === 'disconnected') disconnectedSince ??= now()
        else if (state === 'connected') disconnectedSince = null
      }
      const sending = stream ? await sendTrack(stream) : null
      if (stale()) return sending?.stop()
      track = sending
      if (!track) throw new ApiError('no_video', 'no camera track to send')
      addVideo(conn, track)
      await conn.setLocalDescription(await conn.createOffer())
      await waitIceGathering(conn, ICE_GATHER_MS)
      if (stale()) return
      const sdp = conn.localDescription?.sdp ?? ''
      if (!hasCandidate(sdp)) throw new ApiError('no_candidates', 'ICE gathered no candidates')
      const offer: z.input<typeof RtcOffer> = { live_id: liveId, type: 'offer', sdp, rotate: null }
      const reply = await request(opts.api, 'POST', '/api/live/rtc/offer', { body: offer, signal: ctrl.signal })
      if (stale()) return
      const answer = RtcAnswer.safeParse(reply)
      if (!answer.success) throw new ApiError('bad_response', `offer reply is not an answer: ${answer.error.issues[0]?.message ?? ''}`)
      await conn.setRemoteDescription(answer.data)
    } catch (error) {
      if (!stale()) fail(error)
    }
  }

  function heartbeat() {
    const ping: LiveControl = { type: 'ping', t_client: Math.max(0, Math.round(now())) }
    if (channel?.readyState === 'open') channel.send(JSON.stringify(ping))
  }

  function watchdog() {
    if (!pc || retry) return
    const t = now()
    if (!hello && t - connectStarted > CONNECT_TIMEOUT_MS) lost('connect_timeout')
    else if (hello && t - lastHeard > SILENCE_LIMIT_MS) lost('silence')
    else if (disconnectedSince !== null && t - disconnectedSince > DISCONNECT_GRACE_MS) lost('connection_disconnected')
    else if (hello && heardBytesAt && t - heardBytesAt > RECEIVE_STALL_MS) lost('no_packets')
  }

  function pollStats() {
    const conn = pc
    const my = gen
    conn?.getStats().then(
      (report) => {
        if (my !== gen) return
        const next = readStats(report.values() as Iterable<Stat>)
        if (next.bytesReceived > current.bytesReceived) heardBytesAt = now()
        current = next
      },
      () => {},
    )
  }

  return {
    start(s, handler) {
      stream = s
      onEvent = handler
      void connect()
      timers.push(setInterval(heartbeat, PING_MS), setInterval(watchdog, 250), setInterval(pollStats, STATS_POLL_MS))
    },
    stop(reason) {
      // 切背景之後才真的結束（例：背景太久這組被判斷線）：再呼叫一次 stop() 補刪場次
      if (!stopped) {
        stopped = true
        stopTimers()
        teardown()
      }
      if (reason !== 'suspend') ended = true
      closeIfEnded()
    },
    stats() {
      return {
        framesSent: carried.framesSent + current.framesSent,
        framesDropped: carried.framesDropped + current.framesDropped,
        fps: current.fps,
        reconnects: counts.reconnects,
        eventsReceived: counts.eventsReceived,
        frameSize: current.frameSize,
        transport: 'webrtc',
        path: current.path,
      }
    },
  }
}

/** live 模式的後端入口與守門標頭。 */
export function liveApi(): LiveApi {
  const source = currentSource()
  return { base: source.base(), headers: source.headers() }
}

export function webrtcSupported(): boolean {
  return typeof RTCPeerConnection !== 'undefined' && typeof MediaStream !== 'undefined'
}

export default {
  id: 'webrtc',
  label: { en: 'WebRTC only (video stream)', zh: '只用 WebRTC（影像串流）' },
  priority: 20,
  isSupported: webrtcSupported,
  create: (opts) => createWebRtc({ ...opts, api: liveApi(), userId: ensureUserId(), slot: slotFor(opts) }),
} satisfies TransportDef
