import { currentSource } from '@/lib/api/source'
import { LiveEventSchema, type FeedEvent } from '../protocol'
import type { LiveTransport, TransportDef, TransportOptions, TransportStats } from './index'

/**
 * WebSocket 傳 JPEG（WebRTC 不通時的備援）：照 C1f 草案的 `WS /api/live/ws`。
 * - 上行：每格影像一則二進位 JPEG；每 PING_MS 送 `{"type":"ping"}`。
 * - 下行：一則一個 JSON 事件（protocol.ts）；後端回 ping 的 `stats` 就是心跳。
 * - 送出佇列壅塞（`bufferedAmount` 超過 MAX_BUFFERED_BYTES）時不排隊：只留最新一張，舊的丟掉並計數，
 *   延遲才不會越積越多。
 * - 連線關了、或 HEARTBEAT_TIMEOUT_MS 沒收到任何訊息：送 `link_lost`，自己重連。
 * 對真後端（Pi）的整合在 D8d4；這裡只對過 Worker 的 mock。
 * 待 C1f／D8d4 定：瀏覽器的 WebSocket 不能帶標頭，live 模式的通行碼（lib/api 的 Authorization）
 * 要改用查詢字串、子協定或第一則訊息帶；現在還沒帶。
 */
/** 送 ArrayBuffer 不送 Blob：send 當下 bufferedAmount 就加上去，壅塞判斷才準。 */
export type Frame = { data: ArrayBuffer; width: number; height: number }
export type FrameGrabber = { grab(): Promise<Frame | null>; dispose(): void }

export const PING_MS = 2000
export const HEARTBEAT_TIMEOUT_MS = 6000
export const MAX_BUFFERED_BYTES = 64 * 1024
const RETRY_MS = [250, 500, 1000, 2000]
const JPEG_QUALITY = 0.7
const FPS_WINDOW_MS = 2000

export type WsJpegOptions = TransportOptions & {
  url: string
  /** 測試換成假的 WebSocket */
  WebSocketImpl?: typeof WebSocket
  /** 測試換成假的取影格 */
  createGrabber?: (stream: MediaStream, longEdge: number) => FrameGrabber
  now?: () => number
}

/** `apiBase`（空字串＝同源）→ `ws(s)://…/api/live/ws?exercise=…` */
export function wsUrl(base: string, origin: string, exercise: string): string {
  const url = new URL(`${(base || origin).replace(/\/+$/, '')}/api/live/ws`)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.searchParams.set('exercise', exercise)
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
  let socket: WebSocket | null = null
  let grabber: FrameGrabber | null = null
  let onEvent: (event: FeedEvent) => void = () => {}
  let stopped = false
  let attempt = 0
  let lastHeard = 0
  let pending: Frame | null = null
  let grabbing = false
  let retry: ReturnType<typeof setTimeout> | null = null
  const timers: ReturnType<typeof setInterval>[] = []
  const sentAt: number[] = []
  const counts = { framesSent: 0, framesDropped: 0, reconnects: 0, eventsReceived: 0 }
  let frameSize: TransportStats['frameSize'] = null

  function open() {
    const ws = new WS(opts.url)
    ws.binaryType = 'arraybuffer'
    socket = ws
    lastHeard = now()
    ws.onopen = () => {
      if (socket === ws) lastHeard = now()
    }
    ws.onmessage = (message: MessageEvent) => {
      if (socket !== ws) return
      lastHeard = now()
      attempt = 0 // 後端有回話才算連上：連上就被關的話，重試間隔照樣拉長
      if (typeof message.data !== 'string') return
      let parsed
      try {
        parsed = LiveEventSchema.safeParse(JSON.parse(message.data))
      } catch {
        return
      }
      if (!parsed.success) return // 不認得的事件不理
      counts.eventsReceived += 1
      onEvent(parsed.data)
    }
    ws.onclose = () => {
      if (socket === ws) lost('closed')
    }
  }

  function lost(reason: string) {
    const ws = socket
    socket = null
    if (ws && ws.readyState <= WS.OPEN) ws.close(4000, reason)
    if (pending) {
      counts.framesDropped += 1
      pending = null
    }
    if (stopped) return
    onEvent({ type: 'link_lost', reason })
    const delay = RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)]
    attempt += 1
    retry = setTimeout(() => {
      retry = null
      if (stopped) return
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
        if (!frame || stopped) return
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
    if (socket?.readyState === WS.OPEN) socket.send(JSON.stringify({ type: 'ping' }))
  }

  function watchdog() {
    if (socket && socket.readyState <= WS.OPEN && now() - lastHeard > HEARTBEAT_TIMEOUT_MS) lost('heartbeat')
  }

  return {
    start(stream, handler) {
      onEvent = handler
      grabber = (opts.createGrabber ?? videoGrabber)(stream, opts.longEdge)
      open()
      timers.push(setInterval(tick, 1000 / opts.fps), setInterval(heartbeat, PING_MS), setInterval(watchdog, 500))
    },
    stop() {
      stopped = true
      timers.forEach(clearInterval)
      if (retry) clearTimeout(retry)
      const ws = socket
      socket = null
      ws?.close(1000, 'stop')
      grabber?.dispose()
      grabber = null
      pending = null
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
  create: (opts) => createWsJpeg({ ...opts, url: wsUrl(currentSource().base(), location.origin, opts.exercise) }),
} satisfies TransportDef
