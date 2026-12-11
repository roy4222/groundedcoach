import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FeedEvent } from '../protocol'
import { createAuto, FALLBACK_MS, wsLiveUrl } from './auto'
import type { LiveTransport, TransportStats } from './index'
import type { SessionSlot } from './webrtc'

// 只驗「什麼時候退回、退回時帶什麼」；兩條真的傳輸對真後端看 e2e/live-webrtc.spec.ts。

type Fake = LiveTransport & {
  kind: string
  emit(event: FeedEvent): void
  stopped: (string | undefined)[]
  url?: string
  slot?: SessionSlot
}

function fake(kind: string, sent: number): Fake {
  let handler: (event: FeedEvent) => void = () => {}
  const self: Fake = {
    kind,
    stopped: [],
    start(_stream, onEvent) {
      handler = onEvent
    },
    stop(reason) {
      self.stopped.push(reason)
    },
    stats: (): TransportStats => ({ framesSent: sent, framesDropped: 0, fps: 10, reconnects: 0, eventsReceived: 0, frameSize: null }),
    emit: (event) => handler(event),
  }
  return self
}

function setup(opts: { sessionStatus?: number; sessionError?: Error } = {}) {
  const calls: { method: string; url: string }[] = []
  let failures = opts.sessionError ? 1 : 0
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    calls.push({ method: init.method ?? 'GET', url })
    if (init.method === 'POST') {
      if (failures > 0) {
        failures -= 1
        throw opts.sessionError
      }
      if (opts.sessionStatus) return new Response(JSON.stringify({ error: { code: 'unauthorized', message: 'bad code' } }), { status: opts.sessionStatus })
      return new Response(JSON.stringify({ live_id: 'live_abcdefghijklmnop' }), { status: 201 })
    }
    return new Response('{}', { status: 200 })
  })
  const rtcs: Fake[] = []
  const wss: Fake[] = []
  const slot: SessionSlot = { liveId: null }
  const events: FeedEvent[] = []
  const transport = createAuto({
    exercise: 'bicep_curl',
    fps: 10,
    longEdge: 480,
    params: new URLSearchParams(),
    api: { base: 'https://pi.example', headers: {}, fetch: fetch as unknown as typeof globalThis.fetch },
    userId: 'user_1',
    slot,
    origin: 'https://app.example',
    createRtc: (s) => {
      const t = fake('rtc', 30)
      t.slot = s
      rtcs.push(t)
      return t
    },
    createWs: (url) => {
      const t = fake('ws', 7)
      t.url = url
      wss.push(t)
      return t
    },
  })
  const start = () => transport.start({} as MediaStream, (e) => events.push(e))
  return { transport, rtcs, wss, slot, events, calls, start, fetch: fetch as unknown as typeof globalThis.fetch }
}

/** 同一組（同一個 slot）回前景再建一個自動傳輸，兩條假傳輸記在同一處。 */
function createAgain(t: ReturnType<typeof setup>) {
  return createAuto({
    exercise: 'bicep_curl',
    fps: 10,
    longEdge: 480,
    params: new URLSearchParams(),
    api: { base: 'https://pi.example', headers: {}, fetch: t.fetch },
    userId: 'user_1',
    slot: t.slot,
    origin: 'https://app.example',
    createRtc: (s) => {
      const r = fake('rtc', 0)
      r.slot = s
      t.rtcs.push(r)
      return r
    },
    createWs: (url) => {
      const w = fake('ws', 0)
      w.url = url
      t.wss.push(w)
      return w
    },
  })
}

const hello: FeedEvent = { type: 'hello', live_id: 'live_abcdefghijklmnop' }
const flush = () => vi.advanceTimersByTimeAsync(0)

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('自動（WebRTC，連不上退回 WebSocket）', () => {
  it('先建場次再走 WebRTC；5 秒內收到 hello 就留在 WebRTC，不開 WebSocket', async () => {
    const t = setup()
    t.start()
    await flush()
    expect(t.calls).toEqual([{ method: 'POST', url: 'https://pi.example/api/live/sessions' }])
    expect(t.rtcs).toHaveLength(1)
    expect(t.rtcs[0]!.slot).toBe(t.slot)
    t.rtcs[0]!.emit(hello)
    t.rtcs[0]!.emit({ type: 'rep_counted', count: 1 })
    await vi.advanceTimersByTimeAsync(FALLBACK_MS * 3)
    expect(t.wss).toHaveLength(0)
    expect(t.events.map((e) => e.type)).toEqual(['hello', 'rep_counted'])
    expect(t.transport.stats().transport).toBe('webrtc')
  })

  it('5 秒內沒有 hello：關掉 WebRTC（場次留著）、改走 WebSocket，帶同一個 live_id；張數接著算', async () => {
    const t = setup()
    t.start()
    await flush()
    await vi.advanceTimersByTimeAsync(FALLBACK_MS - 100)
    expect(t.wss).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(200)
    expect(t.rtcs[0]!.stopped).toEqual(['suspend'])
    expect(t.wss).toHaveLength(1)
    expect(t.wss[0]!.url).toBe('wss://pi.example/api/live/ws?live_id=live_abcdefghijklmnop')
    expect(t.transport.stats()).toMatchObject({ transport: 'ws_jpeg', framesSent: 37, path: null })
    t.rtcs[0]!.emit(hello) // 已經換掉的那條，事件不理
    t.wss[0]!.emit(hello)
    expect(t.events).toEqual([hello])
    expect(t.calls.filter((c) => c.method === 'POST')).toHaveLength(1)
  })

  it('一開始 WebRTC 就連不上（link_lost）：不等 5 秒、不讓畫面跳重連中，馬上改走 WebSocket', async () => {
    const t = setup()
    t.start()
    await flush()
    t.rtcs[0]!.emit({ type: 'link_lost', reason: 'POST /api/live/rtc/offer: TypeError: Failed to fetch' })
    await flush()
    expect(t.wss).toHaveLength(1)
    expect(t.events).toEqual([])
  })

  it('後端沒有 WebRTC（rtc_ 開頭的 error）：改走 WebSocket，error 不交給畫面', async () => {
    const t = setup()
    t.start()
    await flush()
    t.rtcs[0]!.emit({ type: 'error', code: 'rtc_webrtc_unavailable', message: '503' })
    await flush()
    expect(t.wss).toHaveLength(1)
    expect(t.events).toEqual([])
  })

  it('WebRTC 連上後斷了：畫面顯示重連中；5 秒內接回就留著，接不回才退回', async () => {
    const t = setup()
    t.start()
    await flush()
    t.rtcs[0]!.emit(hello)
    t.rtcs[0]!.emit({ type: 'link_lost', reason: 'connection_failed' })
    expect(t.events.at(-1)).toEqual({ type: 'link_lost', reason: 'connection_failed' })
    await vi.advanceTimersByTimeAsync(2000)
    t.rtcs[0]!.emit(hello)
    await vi.advanceTimersByTimeAsync(FALLBACK_MS * 2)
    expect(t.wss).toHaveLength(0)
    t.rtcs[0]!.emit({ type: 'link_lost', reason: 'connection_failed' })
    await vi.advanceTimersByTimeAsync(FALLBACK_MS + 100)
    expect(t.wss).toHaveLength(1)
  })

  it('停止：DELETE 場次；切背景：不刪，場次留給回前景續接', async () => {
    const a = setup()
    a.start()
    await flush()
    a.transport.stop('suspend')
    expect(a.rtcs[0]!.stopped).toEqual(['suspend'])
    expect(a.calls.some((c) => c.method === 'DELETE')).toBe(false)
    expect(a.slot.liveId).toBe('live_abcdefghijklmnop')

    const b = setup()
    b.start()
    await flush()
    b.transport.stop()
    expect(b.calls.at(-1)).toEqual({ method: 'DELETE', url: 'https://pi.example/api/live/sessions/live_abcdefghijklmnop' })
    expect(b.slot.liveId).toBeNull()
  })

  it('建場次時後端連不上：送 link_lost 重試；通行碼錯（401）：送 error、不開任何傳輸', async () => {
    const a = setup({ sessionError: new TypeError('Failed to fetch') })
    a.start()
    await flush()
    expect(a.events).toEqual([{ type: 'link_lost', reason: 'session' }])
    await vi.advanceTimersByTimeAsync(600)
    expect(a.rtcs).toHaveLength(1)

    const b = setup({ sessionStatus: 401 })
    b.start()
    await flush()
    expect(b.events).toEqual([{ type: 'error', code: 'live_unauthorized', message: expect.stringContaining('401') }])
    expect(b.rtcs).toHaveLength(0)
  })
})

describe('自動：切背景、停止、場次不在', () => {
  it('退回過 WebSocket 的這一組，切背景再回來直接走 WebSocket（不再等 5 秒 WebRTC）', async () => {
    const a = setup()
    a.start()
    await flush()
    a.rtcs[0]!.emit({ type: 'link_lost', reason: 'offer failed' })
    await flush()
    expect(a.wss).toHaveLength(1)
    a.transport.stop('suspend')
    const again = createAgain(a)
    again.start({} as MediaStream, () => {})
    await flush()
    expect(a.rtcs).toHaveLength(1) // 沒有再開 WebRTC
    expect(a.wss).toHaveLength(2)
    expect(a.wss[1]!.url).toContain(`live_id=${a.slot.liveId}`)
  })

  it('切背景後這一組就結束（背景太久、離開頁面）：再 stop() 一次補刪場次', async () => {
    const t = setup()
    t.start()
    await flush()
    t.transport.stop('suspend')
    expect(t.calls.some((c) => c.method === 'DELETE')).toBe(false)
    t.transport.stop()
    expect(t.calls.filter((c) => c.method === 'DELETE')).toHaveLength(1)
    t.transport.stop()
    expect(t.calls.filter((c) => c.method === 'DELETE')).toHaveLength(1) // 只刪一次
  })

  it('建場次還沒回來就按停止：請求中止；後端剛好已建好也會刪掉', async () => {
    const t = setup()
    t.start()
    t.transport.stop() // POST 還在路上
    await flush()
    expect(t.rtcs).toHaveLength(0)
    expect(t.slot.liveId).toBeNull()
  })

  it('WebRTC 回報場次不在了（rtc_not_found）或沒有鏡頭：不退回、不開新場次，錯誤交給畫面', async () => {
    const t = setup()
    t.start()
    await flush()
    t.slot.liveId = null // webrtc 遇到 404／410 會清掉
    t.rtcs[0]!.emit({ type: 'error', code: 'rtc_not_found', message: '404' })
    await flush()
    expect(t.wss).toHaveLength(0)
    expect(t.events).toEqual([{ type: 'error', code: 'rtc_not_found', message: '404' }])
    expect(t.calls.filter((c) => c.method === 'POST')).toHaveLength(1)

    const u = setup()
    u.start()
    await flush()
    u.rtcs[0]!.emit({ type: 'error', code: 'rtc_no_video', message: 'no camera' })
    await flush()
    expect(u.wss).toHaveLength(0)
    expect(u.events.at(-1)).toMatchObject({ type: 'error', code: 'rtc_no_video' })
  })
})

describe('wsLiveUrl', () => {
  it('apiBase 空字串＝同源；https→wss；帶 live_id', () => {
    expect(wsLiveUrl('', 'http://localhost:5173', 'abc')).toBe('ws://localhost:5173/api/live/ws?live_id=abc')
    expect(wsLiveUrl('https://pi.example/', 'http://x', 'abc')).toBe('wss://pi.example/api/live/ws?live_id=abc')
  })
})
