import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FeedEvent, LiveEvent } from '../protocol'
import { createWsJpeg, HEARTBEAT_TIMEOUT_MS, MAX_BUFFERED_BYTES, PING_MS, wsUrl, type Frame } from './ws_jpeg'

const LIVE_ID = '9f2c4e6a8b0d1f3e5a7c9e1b3d5f7a90'
let seq = 0
/** 照 C1f 的格式補上 seq、t */
const ev = (body: Record<string, unknown>) => ({ seq: ++seq, t: seq / 10, ...body }) as LiveEvent
const hello = (over: Record<string, unknown> = {}) =>
  ev({ type: 'hello', live_id: LIVE_ID, exercise: 'bicep_curl', transport: 'ws', resumed: false, set: 1, count: 0, schema_version: '1.0', ...over })
const rep = (count: number) => ev({ type: 'rep_counted', set: 1, count, timing: null })

/** 假的 WebSocket：記下送了什麼；測試用 open／receive／drop 扮演後端。 */
class FakeWS {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  static all: FakeWS[] = []
  /** 設了就自動回心跳：收到 ping 回 pong */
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
      queueMicrotask(() => this.receive(ev({ type: 'pong', t_client: JSON.parse(data as string).t_client })))
  }
  closedWith: number | null = null
  close(code?: number) {
    if (this.readyState === FakeWS.CLOSED) return
    this.readyState = FakeWS.CLOSED
    this.closedWith = code ?? null
    this.onclose?.({ code: code ?? 1005 })
  }
  open() {
    this.readyState = FakeWS.OPEN
    this.onopen?.({})
  }
  receive(event: unknown) {
    this.onmessage?.({ data: JSON.stringify(event) })
  }
  /** 後端那邊斷了（預設 1006：網路異常） */
  drop(code = 1006) {
    this.readyState = FakeWS.CLOSED
    this.onclose?.({ code })
  }
  pings() {
    return this.sent.filter((d): d is string => typeof d === 'string').map((d) => JSON.parse(d) as { type: string })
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

/** 建好場次、接上第一條連線。openSession 可換成會失敗的。 */
async function setup(openSession: () => Promise<string> = () => Promise.resolve(LIVE_ID)) {
  const events: FeedEvent[] = []
  const closed: string[] = []
  const t = createWsJpeg({
    url: (id) => `ws://test/api/live/ws?live_id=${id}`,
    openSession,
    closeSession: (id) => closed.push(id),
    exercise: 'bicep_curl',
    fps: 10,
    longEdge: 480,
    params: new URLSearchParams(),
    WebSocketImpl: FakeWS as unknown as typeof WebSocket,
    createGrabber: grabber(),
    now: () => Date.now(),
  })
  t.start({} as MediaStream, (e) => events.push(e))
  await vi.advanceTimersByTimeAsync(0) // 等建立場次
  const ws = FakeWS.all[0]
  ws?.open()
  return { t, ws: ws!, events, closed }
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
    const { t, ws } = await setup()
    await vi.advanceTimersByTimeAsync(2000)
    expect(ws.frames()).toHaveLength(20)
    expect(t.stats()).toMatchObject({ framesSent: 20, framesDropped: 0, fps: 10, frameSize: { width: 480, height: 360 } })
  })

  it('送出佇列壅塞時丟掉舊影格（只留最新一張），丟幀數有計；通了先送最新的', async () => {
    const { t, ws } = await setup()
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

  it('收到的事件照 C1f 的格式驗過才交出去；不合的不理', async () => {
    const { t, ws, events } = await setup()
    const ok = [hello(), rep(1)]
    ok.forEach((e) => ws.receive(e))
    ws.receive({ type: 'no_such_event', seq: 9, t: 1 })
    ws.receive({ type: 'rep_counted', count: 2 }) // 少了 seq、t、set（草案的舊格式）
    ws.receive(ev({ type: 'rep_counted', set: 1, count: 0, timing: null })) // count 從 1 起
    ws.onmessage?.({ data: 'not json' })
    expect(events).toEqual(ok)
    expect(t.stats().eventsReceived).toBe(2)
  })
})

describe('ws_jpeg：斷線與重連', () => {
  it('先建立場次再用 live_id 連線；接上就送一次 ping（帶 t_client）', async () => {
    const { ws } = await setup()
    expect(ws.url).toBe(`ws://test/api/live/ws?live_id=${LIVE_ID}`)
    expect(ws.pings()).toEqual([{ type: 'ping', t_client: Date.now() }])
  })

  it('建立場次失敗：送 link_failed，不開連線、不重試', async () => {
    const { events } = await setup(() => Promise.reject(new Error('POST /api/live/sessions → 401 unauthorized')))
    expect(events).toEqual([{ type: 'link_failed', reason: 'Error: POST /api/live/sessions → 401 unauthorized' }])
    await vi.advanceTimersByTimeAsync(10_000)
    expect(FakeWS.all).toHaveLength(0)
  })

  it('連線斷了（1006）自動用同一個 live_id 續接：先送 link_lost，再開新連線', async () => {
    const { t, ws, events } = await setup()
    ws.drop()
    expect(events).toEqual([{ type: 'link_lost', reason: 'closed' }])
    await vi.advanceTimersByTimeAsync(300)
    expect(FakeWS.all).toHaveLength(2)
    expect(FakeWS.all[1]!.url).toBe(ws.url)
    expect(t.stats().reconnects).toBe(1)

    FakeWS.all[1]!.open()
    const resumed = hello({ resumed: true, count: 3 })
    FakeWS.all[1]!.receive(resumed)
    expect(events.at(-1)).toEqual(resumed)
    await vi.advanceTimersByTimeAsync(500)
    expect(FakeWS.all[1]!.frames().length).toBeGreaterThan(0) // 新連線接著送影格
  })

  it.each([1009, 4408])('關閉碼 %i（只是斷線）：照樣續接', async (code) => {
    const { ws, events } = await setup()
    ws.drop(code)
    expect(events).toEqual([{ type: 'link_lost', reason: 'closed' }])
    await vi.advanceTimersByTimeAsync(300)
    expect(FakeWS.all).toHaveLength(2)
  })

  it.each([4404, 4409, 1000])('關閉碼 %i（不要重連）：送 link_failed，不再開連線', async (code) => {
    const { ws, events, t, closed } = await setup()
    ws.drop(code)
    expect(events).toEqual([{ type: 'link_failed', reason: `WebSocket closed (${code})` }])
    await vi.advanceTimersByTimeAsync(10_000)
    expect(FakeWS.all).toHaveLength(1)
    t.stop()
    expect(closed).toEqual([]) // 這一場已經不在了：不用 DELETE
  })

  it('收到 closed 事件後連線關了：不重連、不另外送 link_failed', async () => {
    const { ws, events } = await setup()
    const bye = ev({ type: 'closed', reason: 'superseded' })
    ws.receive(bye)
    ws.drop(4409)
    expect(events).toEqual([bye])
    await vi.advanceTimersByTimeAsync(10_000)
    expect(FakeWS.all).toHaveLength(1)
  })

  it('切到背景：關連線、不送也不重連；回前景用新的相機畫面、同一個 live_id 續接（重連數加 1）', async () => {
    const { t, ws, events } = await setup()
    t.suspend()
    expect(ws.readyState).toBe(FakeWS.CLOSED)
    await vi.advanceTimersByTimeAsync(HEARTBEAT_TIMEOUT_MS + 5000)
    expect(FakeWS.all).toHaveLength(1)
    expect(events).toEqual([]) // 自己關的，不算斷線

    t.resume({} as MediaStream)
    expect(FakeWS.all).toHaveLength(2)
    expect(FakeWS.all[1]!.url).toBe(ws.url)
    expect(t.stats().reconnects).toBe(1)
    FakeWS.all[1]!.open()
    await vi.advanceTimersByTimeAsync(500)
    expect(FakeWS.all[1]!.frames().length).toBeGreaterThan(0)
  })

  it(`後端 ${HEARTBEAT_TIMEOUT_MS / 1000} 秒什麼都沒送：判定斷線並續接`, async () => {
    const { t, ws, events } = await setup()
    await vi.advanceTimersByTimeAsync(HEARTBEAT_TIMEOUT_MS)
    expect(events).toEqual([]) // 還沒超過
    await vi.advanceTimersByTimeAsync(1000)
    expect(events).toEqual([{ type: 'link_lost', reason: 'heartbeat' }])
    expect(ws.readyState).toBe(FakeWS.CLOSED)
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.stats().reconnects).toBe(1)
    expect(FakeWS.all).toHaveLength(2)
  })

  it(`心跳正常時 60 秒都不重連（每 ${PING_MS / 1000} 秒送 ping，後端回 pong）`, async () => {
    FakeWS.autoPong = true
    const { t, ws, events } = await setup()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(events.filter((e) => e.type === 'link_lost')).toEqual([])
    expect(events.filter((e) => e.type === 'pong')).toHaveLength(1 + 60_000 / PING_MS)
    expect(FakeWS.all).toHaveLength(1)
    expect(t.stats().reconnects).toBe(0)
    expect(ws.pings()).toHaveLength(1 + 60_000 / PING_MS) // 接上那一次＋每 10 秒
  })

  it('一直連不上：重試間隔越拉越長（最多 2 秒）', async () => {
    const { ws } = await setup()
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
    const { ws } = await setup()
    ws.drop()
    await vi.advanceTimersByTimeAsync(250)
    FakeWS.all[1]!.open()
    FakeWS.all[1]!.drop()
    await vi.advanceTimersByTimeAsync(499)
    expect(FakeWS.all).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(FakeWS.all).toHaveLength(3)
  })

  it('stop：關連線（1000）、DELETE 這一場，之後不再重連、不再送', async () => {
    const { t, ws, closed } = await setup()
    t.stop()
    expect(ws.readyState).toBe(FakeWS.CLOSED)
    expect(ws.closedWith).toBe(1000)
    expect(closed).toEqual([LIVE_ID])
    await vi.advanceTimersByTimeAsync(10_000)
    expect(FakeWS.all).toHaveLength(1)
    expect(ws.frames()).toHaveLength(0)
  })

  it('場次還在建立就按停止：建好後馬上 DELETE，不開連線', async () => {
    let resolve: (id: string) => void = () => {}
    const { t, closed } = await setup(() => new Promise((r) => (resolve = r)))
    t.stop()
    resolve(LIVE_ID)
    await vi.advanceTimersByTimeAsync(0)
    expect(closed).toEqual([LIVE_ID])
    expect(FakeWS.all).toHaveLength(0)
  })
})

describe('wsUrl', () => {
  it('同源、http→ws、https→wss、apiBase 有路徑也保留', () => {
    expect(wsUrl('', 'http://localhost:5173', LIVE_ID)).toBe(`ws://localhost:5173/api/live/ws?live_id=${LIVE_ID}`)
    expect(wsUrl('https://pi.example/gc/', 'http://x', 'abc')).toBe('wss://pi.example/gc/api/live/ws?live_id=abc')
  })
})
