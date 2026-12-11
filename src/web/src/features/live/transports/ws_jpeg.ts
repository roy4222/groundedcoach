import { currentSource } from '@/lib/api/source'
import { closeLiveSession, openLiveSession } from '../liveApi'
import { LiveEvent, type FeedEvent } from '../protocol'
import type { LiveTransport, TransportDef, TransportOptions, TransportStats } from './index'

/**
 * WebSocket 傳 JPEG（WebRTC 不通時的備援），照 C1f（contracts/api.md「即時」）：
 * - 先 `POST /api/live/sessions` 拿 live_id，再開 `WS /api/live/ws?live_id=…`（瀏覽器的 WebSocket 帶不了標頭，只認 live_id）。
 * - 上行：每格影像一則二進位 JPEG；接上時和之後每 PING_MS 送 `ping`（帶 t_client）。
 * - 下行：一則一個 LiveEvent（照合約驗過才交出去）。
 * - 送出佇列壅塞（`bufferedAmount` 超過 MAX_BUFFERED_BYTES）時不排隊：只留最新一張，舊的丟掉並計數，
 *   延遲才不會越積越多。
 * - 連線關了、或 HEARTBEAT_TIMEOUT_MS 什麼都沒收到：送 `link_lost`，用同一個 live_id 自己續接。
 *   收到 `closed` 事件、或關閉碼是 1000／4404／4409：不重連。
 * - 停止：關連線，`DELETE` 這一場（有算到的那一組後端照 set_end 收尾）。
 * 對真後端（Pi）的整合在 D8d4；這裡只對過 Worker 的 mock（worker/live-mock.ts）。
 */
/** 送 ArrayBuffer 不送 Blob：send 當下 bufferedAmount 就加上去，壅塞判斷才準。 */
export type Frame = { data: ArrayBuffer; width: number; height: number }
export type FrameGrabber = { grab(): Promise<Frame | null>; dispose(): void }

/** C1f：手機每 10 秒送一次 ping。 */
export const PING_MS = 10_000
/** C1f：手機 30 秒什麼都沒收到就當斷線、重連（後端至少每 15 秒送一則 stats）。 */
export const HEARTBEAT_TIMEOUT_MS = 30_000
export const MAX_BUFFERED_BYTES = 64 * 1024
/** C1f 的 WS_CLOSE_CODES 裡不要重連的：1000 這一場結束、4404 live_id 失效、4409 被新連線接走。 */
const FINAL_CLOSE_CODES = new Set([1000, 4404, 4409])
const RETRY_MS = [250, 500, 1000, 2000]
const JPEG_QUALITY = 0.7
const FPS_WINDOW_MS = 2000

export type WsJpegOptions = TransportOptions & {
  /** live_id → WebSocket 網址 */
  url: (liveId: string) => string
  /** 建立場次，回 live_id */
  openSession: () => Promise<string>
  /** 結束場次（不等回應） */
  closeSession: (liveId: string) => void
  /** 測試換成假的 WebSocket */
  WebSocketImpl?: typeof WebSocket
  /** 測試換成假的取影格 */
  createGrabber?: (stream: MediaStream, longEdge: number) => FrameGrabber
  now?: () => number
}

/** `apiBase`（空字串＝同源）→ `ws(s)://…/api/live/ws?live_id=…` */
export function wsUrl(base: string, origin: string, liveId: string): string {
  const url = new URL(`${(base || origin).replace(/\/+$/, '')}/api/live/ws`)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.searchParams.set('live_id', liveId)
  return url.toString()
}

/** 從相機影像取一張 JPEG：長邊縮到 longEdge（不放大）。 */
function videoGrabber(stream: MediaStream, longEdge: number): FrameGrabber {
  const video = document.createElement('video')
  video.muted = true
  video.playsInline = true
  video.srcObject = stream
  video.play().catch(() => {})
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')
  return {
    grab() {
      const { videoWidth: w, videoHeight: h } = video
      if (!ctx || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !w || !h) return Promise.resolve(null)
      const scale = Math.min(1, longEdge / Math.max(w, h))
      const size = { width: Math.round(w * scale), height: Math.round(h * scale) }
      canvas.width = size.width
      canvas.height = size.height
      ctx.drawImage(video, 0, 0, size.width, size.height)
      return new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY)).then(
        async (blob) => (blob ? { data: await blob.arrayBuffer(), ...size } : null),
      )
    },
    dispose() {
      video.pause()
      video.srcObject = null
    },
  }
}

export function createWsJpeg(opts: WsJpegOptions): LiveTransport {
  const WS = opts.WebSocketImpl ?? WebSocket
  const now = opts.now ?? (() => performance.now())
  const makeGrabber = opts.createGrabber ?? videoGrabber
  let socket: WebSocket | null = null
  let grabber: FrameGrabber | null = null
  let onEvent: (event: FeedEvent) => void = () => {}
  let liveId: string | null = null
  let stopped = false
  /** 切到背景：不送、不重連，等 resume */
  let paused = false
  /** 這一場結束了（收到 closed 或不重連的關閉碼）：不再重連，也不用 DELETE */
  let finished = false
  let attempt = 0
  let lastHeard = 0
  let pending: Frame | null = null
  let grabbing = false
  let retry: ReturnType<typeof setTimeout> | null = null
  const timers: ReturnType<typeof setInterval>[] = []
  const sentAt: number[] = []
  const counts = { framesSent: 0, framesDropped: 0, reconnects: 0, eventsReceived: 0 }
  let frameSize: TransportStats['frameSize'] = null

  const ping = (ws: WebSocket) => ws.send(JSON.stringify({ type: 'ping', t_client: Date.now() }))

  function open() {
    if (!liveId || stopped || paused || finished) return
    const ws = new WS(opts.url(liveId))
    ws.binaryType = 'arraybuffer'
    socket = ws
    lastHeard = now()
    ws.onopen = () => {
      if (socket !== ws) return
      lastHeard = now()
      ping(ws)
    }
    ws.onmessage = (message: MessageEvent) => {
      if (socket !== ws) return
      lastHeard = now()
      attempt = 0 // 後端有回話才算連上：連上就被關的話，重試間隔照樣拉長
      if (typeof message.data !== 'string') return
      let parsed
      try {
        parsed = LiveEvent.safeParse(JSON.parse(message.data))
      } catch {
        return
      }
      if (!parsed.success) return // 不合合約的不理
      counts.eventsReceived += 1
      if (parsed.data.type === 'closed') finished = true
      onEvent(parsed.data)
    }
    ws.onclose = (e: CloseEvent) => {
      if (socket !== ws) return
      if (finished) {
        socket = null
        return
      }
      if (FINAL_CLOSE_CODES.has(e.code)) {
        socket = null
        finished = true
        onEvent({ type: 'link_failed', reason: `WebSocket closed (${e.code})` })
        return
      }
      lost('closed')
    }
  }

  /** 丟掉送不出去的那張 */
  function dropPending() {
    if (pending) counts.framesDropped += 1
    pending = null
  }

  /** 關掉目前的連線（不觸發重連） */
  function detach(code: number, reason: string) {
    const ws = socket
    socket = null
    if (ws && ws.readyState <= WS.OPEN) ws.close(code, reason)
    dropPending()
  }

  function lost(reason: string) {
    detach(4000, reason)
    if (stopped || paused) return
    onEvent({ type: 'link_lost', reason })
    const delay = RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)]
    attempt += 1
    retry = setTimeout(() => {
      retry = null
      if (stopped || paused) return
      counts.reconnects += 1
      open()
    }, delay)
  }

  /** 送最新那張；佇列還塞著就先留著（下一張來了它就被丟掉）。 */
  function flush() {
    const ws = socket
    if (!pending || !ws || ws.readyState !== WS.OPEN || ws.bufferedAmount > MAX_BUFFERED_BYTES) return
    ws.send(pending.data)
    counts.framesSent += 1
    frameSize = { width: pending.width, height: pending.height }
    sentAt.push(now())
    pending = null
  }

  function tick() {
    if (grabbing || !grabber || socket?.readyState !== WS.OPEN) return
    grabbing = true
    grabber.grab().then(
      (frame) => {
        grabbing = false
        if (!frame || stopped || paused) return
        if (pending) counts.framesDropped += 1
        pending = frame
        flush()
      },
      () => {
        grabbing = false
      },
    )
  }

  function heartbeat() {
    if (socket?.readyState === WS.OPEN) ping(socket)
  }

  function watchdog() {
    if (socket && socket.readyState <= WS.OPEN && now() - lastHeard > HEARTBEAT_TIMEOUT_MS) lost('heartbeat')
  }

  return {
    start(stream, handler) {
      onEvent = handler
      grabber = makeGrabber(stream, opts.longEdge)
      timers.push(setInterval(tick, 1000 / opts.fps), setInterval(heartbeat, PING_MS), setInterval(watchdog, 500))
      opts.openSession().then(
        (id) => {
          if (stopped) return opts.closeSession(id)
          liveId = id
          open()
        },
        (error: unknown) => {
          if (stopped) return
          finished = true
          onEvent({ type: 'link_failed', reason: String(error) })
        },
      )
    },
    suspend() {
      if (stopped || paused) return
      paused = true
      if (retry) clearTimeout(retry)
      retry = null
      detach(4000, 'background')
      grabber?.dispose()
      grabber = null
    },
    resume(stream) {
      if (stopped || !paused) return
      paused = false
      grabber = makeGrabber(stream, opts.longEdge)
      attempt = 0
      if (!liveId) return // 場次還在建立：建好就接上
      counts.reconnects += 1
      open()
    },
    stop() {
      if (stopped) return
      stopped = true
      timers.forEach(clearInterval)
      if (retry) clearTimeout(retry)
      detach(1000, 'stop')
      if (liveId && !finished) opts.closeSession(liveId)
      grabber?.dispose()
      grabber = null
    },
    stats() {
      const t = now()
      while (sentAt.length > 0 && t - sentAt[0]! > FPS_WINDOW_MS) sentAt.shift()
      return { ...counts, fps: sentAt.length / (FPS_WINDOW_MS / 1000), frameSize }
    },
  }
}

export default {
  id: 'ws_jpeg',
  label: { en: 'WebSocket (JPEG frames)', zh: 'WebSocket（傳 JPEG）' },
  priority: 10,
  isSupported: () =>
    typeof WebSocket !== 'undefined' &&
    typeof document !== 'undefined' &&
    typeof HTMLCanvasElement !== 'undefined' &&
    'toBlob' in HTMLCanvasElement.prototype,
  create: (opts) =>
    createWsJpeg({
      ...opts,
      url: (liveId) => wsUrl(currentSource().base(), location.origin, liveId),
      openSession: () => openLiveSession(opts.exercise),
      closeSession: (liveId) => closeLiveSession(liveId),
    }),
} satisfies TransportDef
