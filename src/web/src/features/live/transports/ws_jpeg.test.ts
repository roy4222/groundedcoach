import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FeedEvent } from '../protocol'
import { createWsJpeg, HEARTBEAT_TIMEOUT_MS, MAX_BUFFERED_BYTES, PING_MS, wsUrl, type Frame } from './ws_jpeg'

/** 假的 WebSocket：記下送了什麼；測試用 open／receive／drop 扮演後端。 */
class FakeWS {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  static all: FakeWS[] = []
  /** 設了就自動回心跳：收到 ping 回 stats */
  static autoPong = false

  readyState = FakeWS.CONNECTING
  bufferedAmount = 0
  binaryType = 'blob'
  sent: unknown[] = []
  onopen: ((e: unknown) => void) | null = null
  onmessage: ((e: { data: unknown }) => void) | null = null
  onclose: ((e: unknown) => void) | null = null

  readonly url: string
  constructor(url: string) {
    this.url = url
    FakeWS.all.push(this)
  }
  send(data: unknown) {
    this.sent.push(data)
    if (FakeWS.autoPong && typeof data === 'string' && JSON.parse(data).type === 'ping')
      queueMicrotask(() => this.receive({ type: 'stats', frames_received: 1, frames_dropped: 0 }))
  }
  close() {
    if (this.readyState === FakeWS.CLOSED) return
    this.readyState = FakeWS.CLOSED
    this.onclose?.({})
  }
  open() {
    this.readyState = FakeWS.OPEN
    this.onopen?.({})
  }
  receive(event: unknown) {
    this.onmessage?.({ data: JSON.stringify(event) })
  }
  /** 後端那邊斷了 */
  drop() {
    this.readyState = FakeWS.CLOSED
    this.onclose?.({})
  }
  frames() {
    return this.sent.filter((d): d is { n: number } => typeof d === 'object')
  }
}

/** 假的取影格：每張帶流水號（看送出去的是不是最新那張）。 */
function grabber() {
  let n = 0
  return () => ({
    grab: () => Promise.resolve({ data: { n: ++n } as unknown as ArrayBuffer, width: 480, height: 360 } satisfies Frame),
    dispose: () => {},
  })
}

function setup() {
  const events: FeedEvent[] = []
  const t = createWsJpeg({
    url: 'ws://test/api/live/ws?exercise=bicep_curl',
    exercise: 'bicep_curl',
    fps: 10,
    longEdge: 480,
    params: new URLSearchParams(),
    WebSocketImpl: FakeWS as unknown as typeof WebSocket,
    createGrabber: grabber(),
    now: () => Date.now(),
  })
  t.start({} as MediaStream, (e) => events.push(e))
  const ws = FakeWS.all[0]!
  ws.open()
  return { t, ws, events }
}

beforeEach(() => {
  vi.useFakeTimers()
  FakeWS.all = []
  FakeWS.autoPong = false
})
afterEach(() => {
  vi.useRealTimers()
})

describe('ws_jpeg：送影格', () => {
  it('不壅塞時每張都送：一秒約 10 張，stats 的 fps 是實際送出的', async () => {
    FakeWS.autoPong = true
    const { t, ws } = setup()
    await vi.advanceTimersByTimeAsync(2000)
    expect(ws.frames()).toHaveLength(20)
    expect(t.stats()).toMatchObject({ framesSent: 20, framesDropped: 0, fps: 10, frameSize: { width: 480, height: 360 } })
  })

  it('送出佇列壅塞時丟掉舊影格（只留最新一張），丟幀數有計；通了先送最新的', async () => {
    const { t, ws } = setup()
    await vi.advanceTimersByTimeAsync(300)
    expect(ws.frames().map((f) => f.n)).toEqual([1, 2, 3])

    ws.bufferedAmount = MAX_BUFFERED_BYTES + 1 // 網路塞住
    await vi.advanceTimersByTimeAsync(1000) // 第 4–13 張：都沒送，只留最新的
    expect(ws.frames()).toHaveLength(3)
    expect(t.stats()).toMatchObject({ framesSent: 3, framesDropped: 9 })

    ws.bufferedAmount = 0 // 通了
    await vi.advanceTimersByTimeAsync(100) // 第 14 張進來：第 13 張丟掉，送第 14 張
    expect(ws.frames().map((f) => f.n)).toEqual([1, 2, 3, 14])
    expect(t.stats()).toMatchObject({ framesSent: 4, framesDropped: 10 })
  })

  it('收到的事件照格式驗過才交出去；不認得的不理', async () => {
    const { t, ws, events } = setup()
    ws.receive({ type: 'hello', live_id: 'L1' })
    ws.receive({ type: 'rep_counted', count: 1 })
    ws.receive({ type: 'no_such_event' })
    ws.receive({ type: 'rep_counted', count: -1 })
    ws.onmessage?.({ data: 'not json' })
    expect(events).toEqual([
      { type: 'hello', live_id: 'L1' },
      { type: 'rep_counted', count: 1 },
    ])
    expect(t.stats().eventsReceived).toBe(2)
  })
})

describe('ws_jpeg：斷線與重連', () => {
  it('連線關閉後自動重連：先送 link_lost，再開新連線', async () => {
    const { t, ws, events } = setup()
    ws.drop()
    expect(events).toEqual([{ type: 'link_lost', reason: 'closed' }])
    await vi.advanceTimersByTimeAsync(300)
    expect(FakeWS.all).toHaveLength(2)
    expect(t.stats().reconnects).toBe(1)

    FakeWS.all[1]!.open()
    FakeWS.all[1]!.receive({ type: 'hello', live_id: 'L2' })
    expect(events.at(-1)).toEqual({ type: 'hello', live_id: 'L2' })
    await vi.advanceTimersByTimeAsync(500)
    expect(FakeWS.all[1]!.frames().length).toBeGreaterThan(0) // 新連線接著送影格
  })

  it(`後端 30 秒不回心跳：${HEARTBEAT_TIMEOUT_MS / 1000} 秒左右判定斷線並重連`, async () => {
    const { t, ws, events } = setup()
    await vi.advanceTimersByTimeAsync(HEARTBEAT_TIMEOUT_MS)
    expect(events).toEqual([]) // 還沒超過
    await vi.advanceTimersByTimeAsync(1000)
    expect(events).toEqual([{ type: 'link_lost', reason: 'heartbeat' }])
    expect(ws.readyState).toBe(FakeWS.CLOSED)
    await vi.advanceTimersByTimeAsync(30_000 - HEARTBEAT_TIMEOUT_MS - 1000)
    expect(t.stats().reconnects).toBeGreaterThanOrEqual(1)
    expect(FakeWS.all.length).toBeGreaterThanOrEqual(2)
  })

  it('心跳正常時 30 秒都不重連（每 2 秒送 ping）', async () => {
    FakeWS.autoPong = true
    const { t, ws, events } = setup()
    await vi.advanceTimersByTimeAsync(30_000)
    expect(events.filter((e) => e.type === 'link_lost')).toEqual([])
    expect(FakeWS.all).toHaveLength(1)
    expect(t.stats().reconnects).toBe(0)
    expect(ws.sent.filter((d) => d === '{"type":"ping"}')).toHaveLength(30_000 / PING_MS)
  })

  it('一直連不上：重試間隔越拉越長（最多 2 秒）', async () => {
    const { ws } = setup()
    ws.drop()
    for (const wait of [250, 500, 1000, 2000, 2000]) {
      const before = FakeWS.all.length
      await vi.advanceTimersByTimeAsync(wait - 1)
      expect(FakeWS.all).toHaveLength(before)
      await vi.advanceTimersByTimeAsync(1)
      expect(FakeWS.all).toHaveLength(before + 1)
      FakeWS.all.at(-1)!.drop()
    }
  })

  it('後端一連上就關（沒回任何訊息）：重試間隔照樣拉長，不會每 250ms 狂連', async () => {
    const { ws } = setup()
    ws.drop()
    await vi.advanceTimersByTimeAsync(250)
    FakeWS.all[1]!.open()
    FakeWS.all[1]!.drop()
    await vi.advanceTimersByTimeAsync(499)
    expect(FakeWS.all).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(FakeWS.all).toHaveLength(3)
  })

  it('stop 之後不再重連、不再送', async () => {
    const { t, ws } = setup()
    t.stop()
    expect(ws.readyState).toBe(FakeWS.CLOSED)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(FakeWS.all).toHaveLength(1)
    expect(ws.frames()).toHaveLength(0)
  })
})

describe('wsUrl', () => {
  it('同源、http→ws、https→wss、apiBase 有路徑也保留', () => {
    expect(wsUrl('', 'http://localhost:5173', 'bicep_curl')).toBe('ws://localhost:5173/api/live/ws?exercise=bicep_curl')
    expect(wsUrl('https://pi.example/gc/', 'http://x', 'squat')).toBe('wss://pi.example/gc/api/live/ws?exercise=squat')
  })
})
