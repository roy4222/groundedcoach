import { LiveControl, RtcOffer } from '@contracts/live'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FeedEvent } from '../protocol'
import {
  CONNECT_TIMEOUT_MS,
  createWebRtc,
  DATA_CHANNEL_LABEL,
  DISCONNECT_GRACE_MS,
  parseIceServers,
  PING_MS,
  readStats,
  RECEIVE_STALL_MS,
  SILENCE_LIMIT_MS,
  type SessionSlot,
} from './webrtc'

// 單元測試只驗狀態機與送出的請求；真的連線（Chromium ↔ aiortc）看 e2e/live-webrtc.spec.ts。

class FakeChannel {
  readyState: RTCDataChannelState = 'connecting'
  sent: string[] = []
  onopen: (() => void) | null = null
  onmessage: ((e: { data: unknown }) => void) | null = null
  onclose: (() => void) | null = null
  readonly label: string
  constructor(label: string) {
    this.label = label
  }
  send(data: string) {
    this.sent.push(data)
  }
  close() {
    this.readyState = 'closed'
  }
  open() {
    this.readyState = 'open'
    this.onopen?.()
  }
  receive(event: unknown) {
    this.onmessage?.({ data: JSON.stringify(event) })
  }
}

class FakePC {
  static all: FakePC[] = []
  /** setLocalDescription 後要不要補候選位址（false＝模擬收集不到） */
  static gatherCandidates = true
  config: RTCConfiguration
  channels: FakeChannel[] = []
  transceivers: { track: unknown; init: RTCRtpTransceiverInit }[] = []
  /** 呼叫順序：驗「資料通道在 createOffer 之前建」 */
  calls: string[] = []
  localDescription: { type: string; sdp: string } | null = null
  remote: { type: string; sdp: string } | null = null
  iceGatheringState: RTCIceGatheringState = 'new'
  connectionState: RTCPeerConnectionState = 'new'
  onconnectionstatechange: (() => void) | null = null
  closed = false
  /** getStats 回的內容（測試改 bytesReceived 扮演後端有沒有在回話） */
  report = new Map<string, Record<string, unknown>>()
  constructor(config: RTCConfiguration) {
    this.config = config
    FakePC.all.push(this)
  }
  createDataChannel(label: string) {
    this.calls.push('channel')
    const ch = new FakeChannel(label)
    this.channels.push(ch)
    return ch
  }
  addTransceiver(track: unknown, init: RTCRtpTransceiverInit) {
    this.calls.push('video')
    this.transceivers.push({ track, init })
  }
  addTrack() {}
  async createOffer() {
    this.calls.push('offer')
    return { type: 'offer', sdp: 'v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n' }
  }
  async setLocalDescription(desc: { type: string; sdp: string }) {
    const sdp = FakePC.gatherCandidates ? `${desc.sdp}a=candidate:1 1 udp 1 192.0.2.10 50000 typ host\r\n` : desc.sdp
    this.localDescription = { ...desc, sdp }
    this.iceGatheringState = FakePC.gatherCandidates ? 'complete' : 'gathering'
  }
  async setRemoteDescription(desc: { type: string; sdp: string }) {
    this.remote = desc
  }
  addEventListener() {}
  removeEventListener() {}
  async getStats() {
    return this.report
  }
  close() {
    this.closed = true
  }
  setState(state: RTCPeerConnectionState) {
    this.connectionState = state
    this.onconnectionstatechange?.()
  }
  get channel() {
    return this.channels[0]!
  }
}

function fakeStream() {
  const stops: number[] = []
  const track = {
    readyState: 'live',
    clone: () => ({
      applyConstraints: () => Promise.resolve(),
      getSettings: () => ({ width: 1280, height: 720 }),
      stop: () => stops.push(1),
    }),
  }
  return { stream: { getVideoTracks: () => [track] } as unknown as MediaStream, stops }
}

type Call = { method: string; url: string; headers: Record<string, string>; body: unknown; keepalive?: boolean }

/** 假後端：記下每個請求；offerStatus 可以讓 offer 回錯。 */
function fakeBackend() {
  const calls: Call[] = []
  let n = 0
  const state = { offerStatus: 200, offerError: null as Error | null, answer: { type: 'answer', sdp: 'v=0\r\nanswer\r\n' } as unknown }
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    const call: Call = {
      method: init.method ?? 'GET',
      url,
      headers: (init.headers ?? {}) as Record<string, string>,
      body: init.body ? JSON.parse(String(init.body)) : undefined,
      keepalive: init.keepalive,
    }
    calls.push(call)
    const json = (status: number, data: unknown) => new Response(JSON.stringify(data), { status })
    if (call.method === 'POST' && url.endsWith('/api/live/sessions')) return json(201, { live_id: `live_${++n}`.padEnd(20, 'x') })
    if (url.endsWith('/api/live/rtc/ice')) return json(200, { iceServers: [{ urls: ['stun:stun.example:3478'], ttl: 60 }] })
    if (url.endsWith('/api/live/rtc/offer')) {
      if (state.offerError) throw state.offerError
      if (state.offerStatus !== 200) return json(state.offerStatus, { error: { code: 'not_found', message: 'gone' } })
      return json(200, state.answer)
    }
    if (call.method === 'DELETE') return json(200, {})
    return json(404, { error: { code: 'not_found', message: url } })
  })
  return { fetch: fetch as unknown as typeof globalThis.fetch, calls, state }
}

const flush = () => vi.advanceTimersByTimeAsync(0)

function setup(slot: SessionSlot = { liveId: null }) {
  const backend = fakeBackend()
  const events: FeedEvent[] = []
  const transport = createWebRtc({
    exercise: 'bicep_curl',
    fps: 10,
    longEdge: 480,
    params: new URLSearchParams(),
    api: { base: 'https://pi.example/', headers: { Authorization: 'Bearer code' }, fetch: backend.fetch },
    userId: 'user_1',
    slot,
    PeerConnection: FakePC as unknown as typeof RTCPeerConnection,
    now: () => Date.now(),
  })
  const { stream, stops } = fakeStream()
  return { backend, events, transport, stream, stops, slot, start: () => transport.start(stream, (e) => events.push(e)) }
}

const hello = { type: 'hello', live_id: 'live_1xxxxxxxxxxxxxx', exercise: 'bicep_curl' }

beforeEach(() => {
  vi.useFakeTimers()
  FakePC.all = []
  FakePC.gatherCandidates = true
})
afterEach(() => {
  vi.useRealTimers()
})

describe('webrtc 傳輸', () => {
  it('照 C1f 的順序：建場次（帶示範碼）→ 拿 ICE → 資料通道先於 offer → 送整份 SDP（含候選位址）→ 套 answer', async () => {
    const t = setup()
    t.start()
    await flush()
    const [create, ice, offer] = t.backend.calls
    expect(create).toMatchObject({ method: 'POST', url: 'https://pi.example/api/live/sessions', body: { exercise: 'bicep_curl', user_id: 'user_1' } })
    expect(create!.headers.Authorization).toBe('Bearer code')
    expect(ice).toMatchObject({ method: 'GET', url: 'https://pi.example/api/live/rtc/ice' })
    expect(ice!.headers.Authorization).toBe('Bearer code')
    const pc = FakePC.all[0]!
    expect(pc.config.iceServers).toEqual([{ urls: ['stun:stun.example:3478'] }]) // ttl 這類多的欄位不傳
    expect(pc.calls).toEqual(['channel', 'video', 'offer'])
    expect(pc.channel.label).toBe(DATA_CHANNEL_LABEL)
    expect(DATA_CHANNEL_LABEL).toBe('gc-events')
    expect(pc.transceivers[0]!.init.direction).toBe('sendonly')
    expect(pc.transceivers[0]!.init.sendEncodings).toEqual([{ maxBitrate: 1_500_000, maxFramerate: 15, scaleResolutionDownBy: 2 }])
    expect(offer!.headers.Authorization).toBeUndefined() // offer 只認 live_id
    // body 照 C1f 的 RtcOffer 驗（strict：多的欄位、沒有候選位址、rotate 不是 0/90/180/270/null 都過不了）
    const body = RtcOffer.parse(offer!.body)
    expect(body.live_id).toBe(t.slot.liveId)
    expect(body.sdp).toMatch(/\na=candidate:/)
    expect(body.rotate).toBeNull() // 瀏覽器送出的畫面已經轉正：不用轉填 null
    expect(pc.remote).toEqual({ type: 'answer', sdp: 'v=0\r\nanswer\r\n' })
  })

  it('事件從資料通道進來交給畫面；不認得的（pong）不交；每 10 秒送 ping', async () => {
    const t = setup()
    t.start()
    await flush()
    const ch = FakePC.all[0]!.channel
    ch.open()
    ch.receive(hello)
    ch.receive({ type: 'pong', seq: 2, t: 1, t_client: 5 })
    ch.receive({ type: 'rep_counted', count: 1 })
    expect(t.events.map((e) => e.type)).toEqual(['hello', 'rep_counted'])
    expect(t.transport.stats().eventsReceived).toBe(2)
    await vi.advanceTimersByTimeAsync(PING_MS)
    expect(LiveControl.parse(JSON.parse(ch.sent.at(-1)!))).toMatchObject({ type: 'ping', t_client: expect.any(Number) })
  })

  it('連線 failed：送 link_lost，用同一個 live_id 重送 offer（不重建場次）；hello 回來算重連一次', async () => {
    const t = setup()
    t.start()
    await flush()
    FakePC.all[0]!.channel.open()
    FakePC.all[0]!.channel.receive(hello)
    const liveId = t.slot.liveId
    FakePC.all[0]!.setState('failed')
    expect(t.events.at(-1)).toEqual({ type: 'link_lost', reason: 'connection_failed' })
    expect(FakePC.all[0]!.closed).toBe(true)
    await vi.advanceTimersByTimeAsync(600)
    expect(FakePC.all).toHaveLength(2)
    const posts = t.backend.calls.filter((c) => c.url.endsWith('/api/live/sessions'))
    expect(posts).toHaveLength(1)
    const offers = t.backend.calls.filter((c) => c.url.endsWith('/rtc/offer'))
    expect(offers.map((c) => (c.body as { live_id: string }).live_id)).toEqual([liveId, liveId])
    expect(t.transport.stats().reconnects).toBe(0)
    FakePC.all[1]!.channel.open()
    FakePC.all[1]!.channel.receive({ ...hello, resumed: true })
    expect(t.transport.stats().reconnects).toBe(1)
  })

  it('disconnected 自己恢復就不算斷；超過寬限才 link_lost', async () => {
    const t = setup()
    t.start()
    await flush()
    const pc = FakePC.all[0]!
    pc.channel.open()
    pc.channel.receive(hello)
    pc.setState('disconnected')
    await vi.advanceTimersByTimeAsync(DISCONNECT_GRACE_MS - 500)
    pc.setState('connected')
    await vi.advanceTimersByTimeAsync(DISCONNECT_GRACE_MS)
    expect(t.events.some((e) => e.type === 'link_lost')).toBe(false)
    pc.setState('disconnected')
    await vi.advanceTimersByTimeAsync(DISCONNECT_GRACE_MS + 500)
    expect(t.events.at(-1)).toEqual({ type: 'link_lost', reason: 'connection_disconnected' })
  })

  it('連上後收不到後端任何封包超過 3 秒（後端停住）：link_lost；封包一直有進來就不算', async () => {
    const t = setup()
    t.start()
    await flush()
    const pc = FakePC.all[0]!
    pc.channel.open()
    pc.channel.receive(hello)
    let bytes = 0
    const tick = () => pc.report.set('t', { id: 't', type: 'transport', bytesReceived: (bytes += 500) })
    for (let i = 0; i < 10; i += 1) {
      tick()
      await vi.advanceTimersByTimeAsync(1000)
    }
    expect(t.events.some((e) => e.type === 'link_lost')).toBe(false)
    await vi.advanceTimersByTimeAsync(RECEIVE_STALL_MS + 1500) // 位元組不再增加
    expect(t.events.at(-1)).toEqual({ type: 'link_lost', reason: 'no_packets' })
  })

  it('一直等不到 hello、或連上後 30 秒沒任何訊息：link_lost', async () => {
    const t = setup()
    t.start()
    await flush()
    await vi.advanceTimersByTimeAsync(CONNECT_TIMEOUT_MS + 500)
    expect(t.events.at(-1)).toEqual({ type: 'link_lost', reason: 'connect_timeout' })
    await vi.advanceTimersByTimeAsync(600)
    const pc = FakePC.all.at(-1)!
    pc.channel.open()
    pc.channel.receive(hello)
    await vi.advanceTimersByTimeAsync(SILENCE_LIMIT_MS + 500)
    expect(t.events.at(-1)).toEqual({ type: 'link_lost', reason: 'silence' })
  })

  it('ICE 一個候選位址都沒收集到：不送 offer（後端會擋），當斷線重試', async () => {
    FakePC.gatherCandidates = false
    const t = setup()
    t.start()
    await vi.advanceTimersByTimeAsync(2500)
    expect(t.backend.calls.some((c) => c.url.endsWith('/rtc/offer'))).toBe(false)
    expect(t.events.at(-1)).toMatchObject({ type: 'link_lost' })
  })

  it('場次不在了（offer 回 404）：送 error、不再重連，也不再刪', async () => {
    const t = setup()
    t.backend.state.offerStatus = 404
    t.start()
    await flush()
    expect(t.events).toEqual([{ type: 'error', code: 'rtc_not_found', message: expect.stringContaining('404') }])
    await vi.advanceTimersByTimeAsync(5000)
    expect(FakePC.all).toHaveLength(1)
    expect(t.slot.liveId).toBeNull()
    t.transport.stop()
    expect(t.backend.calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('answer 不合 C1f 的 RtcAnswer（例：SDP 不是 v=0 開頭、多了欄位）：不套用，當斷線重試', async () => {
    const t = setup()
    t.backend.state.answer = { type: 'answer', sdp: 'not an sdp' }
    t.start()
    await flush()
    expect(FakePC.all[0]!.remote).toBeNull()
    expect(t.events.at(-1)).toMatchObject({ type: 'link_lost', reason: expect.stringContaining('not an answer') })
    t.backend.state.answer = { type: 'answer', sdp: 'v=0\r\nanswer\r\n', extra: 1 }
    await vi.advanceTimersByTimeAsync(600)
    expect(FakePC.all[1]!.remote).toBeNull()
    t.backend.state.answer = { type: 'answer', sdp: 'v=0\r\nanswer\r\n' }
    await vi.advanceTimersByTimeAsync(1100)
    expect(FakePC.all.at(-1)!.remote).toEqual({ type: 'answer', sdp: 'v=0\r\nanswer\r\n' })
  })

  it('offer 送不出去（後端連不上）：link_lost 後重試', async () => {
    const t = setup()
    t.backend.state.offerError = new TypeError('Failed to fetch')
    t.start()
    await flush()
    expect(t.events.at(-1)).toMatchObject({ type: 'link_lost', reason: expect.stringContaining('Failed to fetch') })
    t.backend.state.offerError = null
    await vi.advanceTimersByTimeAsync(600)
    expect(FakePC.all).toHaveLength(2)
  })

  it('停止：關連線、停掉送出的軌道、DELETE 場次（keepalive）；切背景只關連線，下一個傳輸沿用同一場', async () => {
    const slot: SessionSlot = { liveId: null }
    const a = setup(slot)
    a.start()
    await flush()
    const liveId = slot.liveId
    a.transport.stop('suspend')
    expect(FakePC.all[0]!.closed).toBe(true)
    expect(a.stops).toHaveLength(1)
    expect(a.backend.calls.some((c) => c.method === 'DELETE')).toBe(false)
    expect(slot.liveId).toBe(liveId)

    const b = setup(slot)
    b.start()
    await flush()
    expect(b.backend.calls.some((c) => c.url.endsWith('/api/live/sessions') && c.method === 'POST')).toBe(false)
    expect((b.backend.calls.find((c) => c.url.endsWith('/rtc/offer'))!.body as { live_id: string }).live_id).toBe(liveId)
    b.transport.stop()
    const del = b.backend.calls.find((c) => c.method === 'DELETE')!
    expect(del.url).toBe(`https://pi.example/api/live/sessions/${liveId}`)
    expect(del.keepalive).toBe(true)
    expect(slot.liveId).toBeNull()
  })
})

describe('webrtc 傳輸：自查補的情況', () => {
  it('切背景後才真的結束：再 stop() 一次補刪場次，只刪一次', async () => {
    const t = setup()
    t.start()
    await flush()
    t.transport.stop('suspend')
    expect(t.backend.calls.some((c) => c.method === 'DELETE')).toBe(false)
    t.transport.stop()
    t.transport.stop()
    expect(t.backend.calls.filter((c) => c.method === 'DELETE')).toHaveLength(1)
  })

  it('重連次數只算真的接回的（重試好幾次才接回算一次）', async () => {
    const t = setup()
    t.start()
    await flush()
    FakePC.all[0]!.channel.open()
    FakePC.all[0]!.channel.receive(hello)
    t.backend.state.offerError = new TypeError('Failed to fetch')
    FakePC.all[0]!.setState('failed')
    await vi.advanceTimersByTimeAsync(600) // 第 1 次重試：offer 送不出去
    await vi.advanceTimersByTimeAsync(1100) // 第 2 次重試
    expect(t.transport.stats().reconnects).toBe(0)
    t.backend.state.offerError = null
    await vi.advanceTimersByTimeAsync(2100)
    FakePC.all.at(-1)!.channel.open()
    FakePC.all.at(-1)!.channel.receive(hello)
    expect(t.transport.stats().reconnects).toBe(1)
  })

  it('ICE 設定壞掉（RTCPeerConnection 建不起來）：送 rtc_bad_ice_config，不無限重試', async () => {
    const Broken = class {
      constructor() {
        throw new DOMException('bad turn url', 'InvalidAccessError')
      }
    } as unknown as typeof RTCPeerConnection
    const backend = fakeBackend()
    const events: FeedEvent[] = []
    const transport = createWebRtc({
      exercise: 'bicep_curl',
      fps: 10,
      longEdge: 480,
      params: new URLSearchParams(),
      api: { base: '', headers: {}, fetch: backend.fetch },
      userId: 'user_1',
      PeerConnection: Broken,
      now: () => Date.now(),
    })
    transport.start(fakeStream().stream, (e) => events.push(e))
    await vi.advanceTimersByTimeAsync(5000)
    expect(events).toEqual([{ type: 'error', code: 'rtc_bad_ice_config', message: expect.stringContaining('bad turn url') }])
  })
})

describe('readStats', () => {
  it('送出張數、每秒張數、影格大小、丟掉的張數；選上的候選位址是 relay＝經 TURN', () => {
    const report = [
      { id: 'o', type: 'outbound-rtp', kind: 'video', framesSent: 140, framesPerSecond: 15, frameWidth: 640, frameHeight: 480, mediaSourceId: 'm' },
      { id: 'm', type: 'media-source', kind: 'video', frames: 150 },
      { id: 't', type: 'transport', selectedCandidatePairId: 'p', bytesReceived: 1234 },
      { id: 'p', type: 'candidate-pair', localCandidateId: 'l', state: 'succeeded', nominated: true },
      { id: 'l', type: 'local-candidate', candidateType: 'relay' },
    ]
    expect(readStats(report)).toEqual({ framesSent: 140, framesDropped: 10, fps: 15, frameSize: { width: 640, height: 480 }, path: 'relay', bytesReceived: 1234 })
    report[4] = { id: 'l', type: 'local-candidate', candidateType: 'srflx' }
    expect(readStats(report).path).toBe('direct')
    expect(readStats([]).framesSent).toBe(0)
  })
})

describe('parseIceServers', () => {
  it('只留 urls、username、credential；urls 可以是字串；沒有 urls 的跳過', () => {
    expect(
      parseIceServers({
        iceServers: [
          { urls: 'stun:a:3478' },
          { urls: ['turn:b:3478?transport=udp'], username: 'u', credential: 'c', ttl: 600 },
          { urls: [] },
        ],
        expires_at: null,
      }),
    ).toEqual([{ urls: ['stun:a:3478'] }, { urls: ['turn:b:3478?transport=udp'], username: 'u', credential: 'c' }])
    expect(() => parseIceServers({})).toThrow(/iceServers/)
  })
})
