import { ensureUserId } from '@/app/user'
import type { FeedEvent } from '../protocol'
import type { LiveTransport, TransportDef, TransportOptions, TransportStats } from './index'
import {
  closeSession,
  createWebRtc,
  isFatal,
  liveApi,
  openSession,
  slotFor,
  webrtcSupported,
  type LiveApi,
  type SessionSlot,
} from './webrtc'
import { createWsJpeg } from './ws_jpeg'

/**
 * 自動（live 模式的預設）：先走 WebRTC，連不上就退回 WebSocket 傳 JPEG（ws_jpeg）。
 * 兩條用同一個 live_id（C1f：`WS /api/live/ws?live_id=…`），後端那一場不換，次數延續。
 * - 一開始：WebRTC 回報連不上（offer 送不出去、後端沒有 WebRTC），或 FALLBACK_MS 內沒收到 hello，就退回。
 *   這段還算「連線中」，WebRTC 的 link_lost 不交給畫面。
 * - WebRTC 連上後斷了：畫面顯示重連中，WebRTC 自己重連；FALLBACK_MS 內沒接回也退回。
 * - 退回後這一組都走 WebSocket（ws_jpeg 自己重連；切背景再回來也直接走 WebSocket）。
 * - 後端說場次不在了（404／410）或沒有鏡頭：不退回（退回也接不上同一場），把錯誤交給畫面結束這一組。
 * 畫面從 `stats().transport` 看目前走哪一條。
 */
export const FALLBACK_MS = 5_000
const SESSION_RETRY_MS = [500, 1000, 2000]

/** `WS /api/live/ws?live_id=…`（apiBase 空字串＝同源）。 */
export function wsLiveUrl(base: string, origin: string, liveId: string): string {
  const url = new URL(`${(base || origin).replace(/\/+$/, '')}/api/live/ws`)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.searchParams.set('live_id', liveId)
  return url.toString()
}

export type AutoOptions = TransportOptions & {
  api: LiveApi
  userId: string
  slot?: SessionSlot
  /** apiBase 是空字串時 WebSocket 連哪個網站 */
  origin: string
  /** 測試換掉兩條傳輸 */
  createRtc?: (slot: SessionSlot) => LiveTransport
  createWs?: (url: string) => LiveTransport
}

const sum = (a: TransportStats | null, b: TransportStats | null): TransportStats | null =>
  !a || !b
    ? (a ?? b)
    : {
        ...b,
        framesSent: a.framesSent + b.framesSent,
        framesDropped: a.framesDropped + b.framesDropped,
        reconnects: a.reconnects + b.reconnects,
        eventsReceived: a.eventsReceived + b.eventsReceived,
        frameSize: b.frameSize ?? a.frameSize,
      }

export function createAuto(opts: AutoOptions): LiveTransport {
  const slot = opts.slot ?? { liveId: null }
  const makeRtc = opts.createRtc ?? ((s: SessionSlot) => createWebRtc({ ...opts, slot: s }))
  const makeWs = opts.createWs ?? ((url: string) => createWsJpeg({ ...opts, url }))
  let via: 'webrtc' | 'ws_jpeg' = 'webrtc'
  let inner: LiveTransport | null = null
  /** WebRTC 那條（已經關掉）的數字 */
  let carried: TransportStats | null = null
  let stream: MediaStream | null = null
  let onEvent: (event: FeedEvent) => void = () => {}
  let stopped = false
  /** 真的結束（不是切背景）：場次要刪 */
  let ended = false
  const aborter = new AbortController()
  /** WebRTC 收到過 hello */
  let committed = false
  let fallbackTimer: ReturnType<typeof setTimeout> | null = null
  let sleepTimer: ReturnType<typeof setTimeout> | null = null

  function arm() {
    fallbackTimer ??= setTimeout(() => {
      fallbackTimer = null
      void fallBack()
    }, FALLBACK_MS)
  }

  function disarm() {
    if (fallbackTimer) clearTimeout(fallbackTimer)
    fallbackTimer = null
  }

  const sleep = (ms: number) =>
    new Promise<void>((resolve) => {
      sleepTimer = setTimeout(resolve, ms)
    })

  /** 結束這一場（DELETE）；只刪一次 */
  function closeIfEnded() {
    if (ended && slot.liveId) {
      closeSession(opts.api, slot.liveId)
      slot.liveId = null
    }
  }

  /** 確保有場次；後端連不上就送 link_lost 重試，通行碼錯這類就送 error。回 false＝不用再做了。 */
  async function ensureSession(): Promise<boolean> {
    for (let attempt = 0; !stopped && !slot.liveId; attempt += 1) {
      try {
        slot.liveId = await openSession(opts.api, opts.exercise, opts.userId, aborter.signal)
        closeIfEnded() // 建好之前就按了停止：建好就刪
      } catch (error) {
        if (stopped) return false
        if (isFatal(error)) {
          onEvent({ type: 'error', code: `live_${error.code}`, message: error.message })
          return false
        }
        onEvent({ type: 'link_lost', reason: 'session' })
        await sleep(SESSION_RETRY_MS[Math.min(attempt, SESSION_RETRY_MS.length - 1)])
      }
    }
    return !stopped
  }

  function onRtcEvent(event: FeedEvent) {
    if (stopped || via !== 'webrtc') return
    if (event.type === 'hello') {
      committed = true
      disarm()
    } else if (event.type === 'link_lost') {
      if (!committed) return void fallBack() // 還沒連上過：不讓畫面跳重連中，直接改走 WebSocket
      arm()
    } else if (event.type === 'error' && event.code.startsWith('rtc_') && slot.liveId && event.code !== 'rtc_no_video') {
      return void fallBack() // WebRTC 這條不能用（例：offer 被擋、ICE 設定壞掉），場次還在：改走 WebSocket
    }
    onEvent(event)
  }

  async function fallBack() {
    if (stopped || via !== 'webrtc') return
    via = 'ws_jpeg'
    slot.ws = true
    disarm()
    carried = inner?.stats() ?? null
    inner?.stop('suspend')
    inner = null
    if (!(await ensureSession()) || !stream) return
    const ws = makeWs(wsLiveUrl(opts.api.base, opts.origin, slot.liveId!))
    inner = ws
    ws.start(stream, (event) => {
      if (!stopped && inner === ws) onEvent(event)
    })
  }

  return {
    start(s, handler) {
      stream = s
      onEvent = handler
      void ensureSession().then((ok) => {
        if (!ok || via !== 'webrtc') return
        if (slot.ws) return void fallBack() // 這一組先前已退回 WebSocket（切背景再回來）
        const rtc = makeRtc(slot)
        inner = rtc
        arm()
        rtc.start(s, onRtcEvent)
      })
    },
    stop(reason) {
      // 切背景之後才真的結束：再呼叫一次 stop() 補刪場次
      if (!stopped) {
        stopped = true
        disarm()
        if (sleepTimer) clearTimeout(sleepTimer)
        if (reason !== 'suspend') aborter.abort() // 切背景時讓建到一半的場次建完，回前景沿用
        inner?.stop('suspend')
        inner = null
      }
      if (reason !== 'suspend') {
        ended = true
        slot.ws = false
      }
      closeIfEnded()
    },
    stats() {
      const merged = sum(carried, inner?.stats() ?? null) ?? {
        framesSent: 0,
        framesDropped: 0,
        fps: 0,
        reconnects: 0,
        eventsReceived: 0,
        frameSize: null,
      }
      return { ...merged, transport: via, path: via === 'webrtc' ? merged.path : null }
    },
  }
}

export default {
  id: 'webrtc_auto',
  label: { en: 'WebRTC, or WebSocket if it fails in 5 s', zh: 'WebRTC，5 秒連不上改用 WebSocket' },
  priority: 30,
  isSupported: webrtcSupported,
  create: (opts) =>
    createAuto({ ...opts, api: liveApi(), userId: ensureUserId(), slot: slotFor(opts), origin: location.origin }),
} satisfies TransportDef
