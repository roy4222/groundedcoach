import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LiveEventTimeline } from '@contracts/live'
import type { FeedEvent, LiveEvent } from './protocol'
import fixtureTransport, { loadTimeline } from './transports/fixture'
import type { LiveTransport } from './transports'
import {
  createLiveSession,
  INITIAL_SNAPSHOT,
  MAX_CUES_PER_SET,
  RECONNECT_LIMIT_MS,
  step,
  type LiveSnapshot,
  type SessionInput,
} from './useLiveSession'

// C1f 的兩段範例時間軸（contracts/fixtures/live_event/），加上前端自己的 five_cues（故意一組 5 則提示）
const BICEP = await loadTimeline('bicep_curl_10reps')
const RESUME = await loadTimeline('ws_resume_discarded')
const FIVE = await loadTimeline('five_cues')
const stream = {} as MediaStream

const hello = (over: Partial<Extract<LiveEvent, { type: 'hello' }>> = {}): LiveEvent => ({
  type: 'hello',
  seq: 1,
  t: 0.1,
  live_id: '0123456789abcdef0123',
  exercise: 'bicep_curl',
  transport: 'ws',
  resumed: false,
  set: 1,
  count: 0,
  schema_version: '1.0',
  ...over,
})
const rep = (count: number): LiveEvent => ({ type: 'rep_counted', seq: count + 1, t: count, set: 1, count, timing: null })

/** 把輸入一個個餵給狀態機，記下每次狀態有變時的狀態。 */
function run(inputs: SessionInput[], from: LiveSnapshot = INITIAL_SNAPSHOT) {
  let s = from
  const states = [s.state]
  const forwarded: FeedEvent[] = []
  for (const input of inputs) {
    const { next, forward } = step(s, input)
    if (forward && input.type === 'event') forwarded.push(input.event)
    if (next.state !== s.state) states.push(next.state)
    s = next
  }
  return { s, states, forwarded }
}

/** 時間軸的 t（秒）→ 狀態機的 at（毫秒） */
const asInputs = (events: LiveEvent[], offset = 0): SessionInput[] =>
  events.map((event) => ({ type: 'event', event, at: offset + event.t * 1000 }))

describe('範例時間軸', () => {
  it('C1f 的兩段照合約的跨則規則；five_cues 單則都合格式，只有「一組超過 3 則」不合（故意的）', () => {
    expect(LiveEventTimeline.safeParse(BICEP).success).toBe(true)
    expect(LiveEventTimeline.safeParse(RESUME).success).toBe(true)
    const five = LiveEventTimeline.safeParse(FIVE)
    expect(five.success).toBe(false)
    const messages = five.error!.issues.map((i) => i.message)
    expect(messages.length).toBeGreaterThan(0)
    for (const m of messages) expect(m).toMatch(/超過 3 則|n_in_set/)
  })
})

describe('狀態機照範例時間軸走', () => {
  it('bicep_curl_10reps：idle → connecting → live → ended，次數 10、帶 session_id', () => {
    const { s, states } = run([{ type: 'start', at: 0 }, ...asInputs(BICEP)])
    expect(states).toEqual(['idle', 'connecting', 'live', 'ended'])
    expect(s).toMatchObject({
      count: 10,
      endReason: 'set_end',
      sessionId: 'demo-live-bicep-0001',
      liveId: '9f2c4e6a8b0d1f3e5a7c9e1b3d5f7a90',
      serverStats: { framesReceived: 357, framesDropped: 33 }, // set_end 前最後一則 stats
    })
    expect(s.cuesShown).toBe(2)
    expect(s.cuesDropped).toBe(0)
  })

  it('ws_resume_discarded：bad_frame 不斷線、stalled 不改狀態、續接的 hello 帶回次數，set_discarded 結束', () => {
    const { s, states, forwarded } = run([{ type: 'start', at: 0 }, ...asInputs(RESUME)])
    expect(states).toEqual(['idle', 'connecting', 'live', 'ended'])
    expect(s).toMatchObject({ count: 1, endReason: 'discarded', sessionId: null })
    expect(s.errorMessage).toContain('bad_frame')
    expect(forwarded.map((e) => e.type)).toContain('stalled')
  })

  it('斷線事件進 reconnecting；續接後收到 hello 回到 live，次數以 hello 為準', () => {
    const half = BICEP.findIndex((e) => e.type === 'rep_counted' && e.count === 5)
    const last = BICEP[half]!
    const { s, states } = run([
      { type: 'start', at: 0 },
      ...asInputs(BICEP.slice(0, half + 1)),
      { type: 'event', event: { type: 'link_lost', reason: 'closed' }, at: 15_000 },
      { type: 'tick', at: 15_000 + RECONNECT_LIMIT_MS }, // 剛好 10 秒：還不結束
      { type: 'event', event: hello({ seq: last.seq + 1, t: 25, resumed: true, count: 5 }), at: 25_000 },
      ...asInputs(BICEP.slice(half + 1), 11_000),
    ])
    expect(states).toEqual(['idle', 'connecting', 'live', 'reconnecting', 'live', 'ended'])
    expect(s.count).toBe(10)
    expect(s.reconnectingSince).toBeNull()
  })

  it('reconnecting 超過 10 秒就結束（connection lost）', () => {
    const { s, states } = run([
      { type: 'start', at: 0 },
      { type: 'event', event: hello(), at: 100 },
      { type: 'event', event: { type: 'link_lost', reason: 'heartbeat' }, at: 1000 },
      { type: 'event', event: { type: 'link_lost', reason: 'closed' }, at: 5000 }, // 重連又失敗：從第一次斷線起算
      { type: 'tick', at: 1000 + RECONNECT_LIMIT_MS + 1 },
    ])
    expect(states).toEqual(['idle', 'connecting', 'live', 'reconnecting', 'ended'])
    expect(s.endReason).toBe('lost')
  })

  it('接不回來（link_failed）：以 error 結束，留下原因', () => {
    const { s } = run([
      { type: 'start', at: 0 },
      { type: 'event', event: { type: 'link_failed', reason: 'POST /api/live/sessions → 401 unauthorized' }, at: 100 },
    ])
    expect(s).toMatchObject({ state: 'ended', endReason: 'error', errorMessage: 'POST /api/live/sessions → 401 unauthorized' })
  })

  it('closed 事件結束這一組：引擎出錯（error）算 error，其他算 closed', () => {
    const closed = (reason: 'error' | 'superseded'): SessionInput => ({
      type: 'event',
      event: { type: 'closed', seq: 3, t: 1, reason },
      at: 300,
    })
    const engine: SessionInput = {
      type: 'event',
      event: { type: 'error', seq: 2, t: 0.9, code: 'engine_error', message: 'pose model crashed' },
      at: 200,
    }
    const failed = run([{ type: 'start', at: 0 }, { type: 'event', event: hello(), at: 100 }, engine, closed('error')])
    expect(failed.states).toEqual(['idle', 'connecting', 'live', 'ended'])
    expect(failed.s).toMatchObject({ endReason: 'error', errorMessage: 'engine_error: pose model crashed' })
    expect(run([{ type: 'start', at: 0 }, closed('superseded')]).s.endReason).toBe('closed')
  })

  it('按停止：ended（stopped）；結束後的事件不改狀態', () => {
    const { s, states } = run([
      { type: 'start', at: 0 },
      { type: 'event', event: hello(), at: 100 },
      { type: 'event', event: rep(1), at: 150 },
      { type: 'event', event: rep(2), at: 200 },
      { type: 'stop', at: 300 },
      { type: 'event', event: rep(3), at: 400 },
    ])
    expect(states).toEqual(['idle', 'connecting', 'live', 'ended'])
    expect(s).toMatchObject({ endReason: 'stopped', count: 2 })
  })

  it('還沒開始（idle）收到的事件不理', () => {
    const { s } = run(asInputs(BICEP))
    expect(s).toBe(INITIAL_SNAPSHOT)
  })

  it('切到背景進 reconnecting；開始下一組時次數、提示歸零', () => {
    const { s } = run([
      { type: 'start', at: 0 },
      ...asInputs(BICEP),
      { type: 'start', at: 90_000 },
      { type: 'event', event: hello(), at: 90_100 },
      { type: 'suspend', at: 91_000 },
    ])
    expect(s).toMatchObject({ state: 'reconnecting', setNo: 2, count: 0, cuesShown: 0, reconnectingSince: 91_000 })
  })
})

describe('一組最多 3 則提示（前端自己守）', () => {
  it(`five_cues：只交出前 ${MAX_CUES_PER_SET} 則，其餘計數丟棄`, () => {
    const { s, forwarded } = run([{ type: 'start', at: 0 }, ...asInputs(FIVE)])
    const cues = forwarded.filter((e) => e.type === 'cue')
    expect(cues.map((c) => c.rule_id)).toEqual(['upper_arm_swing', 'trunk_swing', 'eccentric_fast'])
    expect(s.cuesShown).toBe(3)
    expect(s.cuesDropped).toBe(2)
  })

  it('3 則以內全部交出', () => {
    const { forwarded } = run([{ type: 'start', at: 0 }, ...asInputs(BICEP)])
    expect(forwarded.filter((e) => e.type === 'cue').map((c) => c.rule_id)).toEqual(['trunk_swing', 'upper_arm_swing'])
  })
})

describe('createLiveSession：接上傳輸', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  const params = (q: string) => ({ exercise: 'bicep_curl', fps: 10, longEdge: 480, params: new URLSearchParams(q) })
  const replay = (q: string) => () => fixtureTransport.create(params(q))

  /** 手動控制的假傳輸：記下呼叫了什麼；stats 固定回 sent 張。 */
  function manual(sent = 0) {
    const made: { emit: (e: FeedEvent) => void; calls: string[]; resumedWith: MediaStream[] }[] = []
    const factory = (): LiveTransport => {
      const handle = { emit: (_e: FeedEvent) => {}, calls: [] as string[], resumedWith: [] as MediaStream[] }
      made.push(handle)
      return {
        start: (_stream, onEvent) => {
          handle.emit = onEvent
        },
        suspend: () => handle.calls.push('suspend'),
        resume: (s) => {
          handle.calls.push('resume')
          handle.resumedWith.push(s)
        },
        stop: () => handle.calls.push('stop'),
        stats: () => ({ framesSent: sent, framesDropped: 1, fps: 10, reconnects: 0, eventsReceived: 2, frameSize: null }),
      }
    }
    return { made, factory }
  }

  it('假傳輸重播 bicep_curl_10reps：狀態依序走完、cues 收到 2 則、結束時關掉傳輸', async () => {
    const session = createLiveSession({ now: () => Date.now() })
    const states: string[] = []
    session.subscribe(() => states.push(session.getSnapshot().state))
    const fed: FeedEvent[] = []
    session.feed.subscribe((e) => fed.push(e))
    const stop = vi.fn()
    session.start(stream, () => Object.assign(replay('fixture=bicep_curl_10reps&speed=4')(), { stop }))
    expect(session.getSnapshot().state).toBe('connecting')
    await vi.advanceTimersByTimeAsync(10_000)

    expect([...new Set(states)]).toEqual(['connecting', 'live', 'ended'])
    expect(session.getSnapshot()).toMatchObject({ count: 10, endReason: 'set_end' })
    expect(fed.filter((e) => e.type === 'cue')).toHaveLength(2)
    expect(stop).toHaveBeenCalledTimes(1)
    expect(session.stats()?.eventsReceived).toBe(20) // 到 set_end 為止
  })

  it('同一頁做第二組：setNo 變 2、次數與提示重新算（休息倒數、文字提示靠 setNo 分組）', async () => {
    const session = createLiveSession({ now: () => Date.now() })
    session.start(stream, replay('fixture=five_cues'))
    await vi.advanceTimersByTimeAsync(6000)
    expect(session.getSnapshot()).toMatchObject({ state: 'ended', setNo: 1, count: 5, cuesDropped: 2 })
    session.start(stream, replay('fixture=bicep_curl_10reps&speed=8'))
    expect(session.getSnapshot()).toMatchObject({ state: 'connecting', setNo: 2, count: 0, cuesShown: 0, cuesDropped: 0 })
    await vi.advanceTimersByTimeAsync(6000)
    expect(session.getSnapshot()).toMatchObject({ state: 'ended', setNo: 2, count: 10, endReason: 'set_end' })
  })

  it('傳輸建立失敗：這一組以 error 結束，不會卡在連線中', async () => {
    const session = createLiveSession({ now: () => Date.now() })
    session.start(stream, () => {
      throw new TypeError('bad apiBase')
    })
    expect(session.getSnapshot()).toMatchObject({ state: 'ended', endReason: 'error' })
    expect(session.getSnapshot().errorMessage).toContain('bad apiBase')
    await vi.advanceTimersByTimeAsync(20_000)
    expect(session.getSnapshot().state).toBe('ended')
  })

  it('suspend／resume 用同一個傳輸（同一個 live_id 續接）：收到續接的 hello 回到 live', async () => {
    const { made, factory } = manual(30)
    const session = createLiveSession({ now: () => Date.now() })
    session.start(stream, factory)
    made[0]!.emit(hello())
    made[0]!.emit(rep(1))
    session.suspend()
    expect(made[0]!.calls).toEqual(['suspend'])
    expect(session.getSnapshot().state).toBe('reconnecting')
    expect(session.needsResume()).toBe(true)
    await vi.advanceTimersByTimeAsync(3000)
    const fresh = {} as MediaStream
    session.resume(fresh)
    expect(made).toHaveLength(1)
    expect(made[0]!.calls).toEqual(['suspend', 'resume'])
    expect(made[0]!.resumedWith).toEqual([fresh])
    expect(session.needsResume()).toBe(false)
    made[0]!.emit(hello({ resumed: true, count: 1 }))
    expect(session.getSnapshot()).toMatchObject({ state: 'live', count: 1 })
    expect(session.stats()).toMatchObject({ framesSent: 30 })
  })

  it('斷線重連中切到背景：也交給傳輸暫停，回前景用新的相機畫面續接', () => {
    const { made, factory } = manual()
    const session = createLiveSession({ now: () => Date.now() })
    session.start(stream, factory)
    made[0]!.emit(hello())
    made[0]!.emit({ type: 'link_lost', reason: 'closed' })
    expect(session.needsResume()).toBe(false) // 傳輸自己在重連
    session.suspend()
    expect(made[0]!.calls).toEqual(['suspend'])
    expect(session.needsResume()).toBe(true)
    session.resume(stream)
    expect(made[0]!.calls).toEqual(['suspend', 'resume'])
  })

  it('背景超過 10 秒才回來：直接結束、關掉傳輸，不再續接；結束後不需要重連', async () => {
    const { made, factory } = manual()
    const session = createLiveSession({ now: () => Date.now() })
    session.start(stream, factory)
    await vi.advanceTimersByTimeAsync(1000)
    session.suspend()
    vi.setSystemTime(Date.now() + RECONNECT_LIMIT_MS + 5000) // 背景時計時器不跑：只動時鐘
    session.resume(stream)
    expect(session.getSnapshot()).toMatchObject({ state: 'ended', endReason: 'lost' })
    expect(made[0]!.calls).toEqual(['suspend', 'stop'])
    expect(session.needsResume()).toBe(false)
  })

  it('假傳輸切到背景就停播；回前景先送續接的 hello（帶目前的次數），再播剩下的', async () => {
    const session = createLiveSession({ now: () => Date.now() })
    const fed: FeedEvent[] = []
    session.feed.subscribe((e) => fed.push(e))
    session.start(stream, replay('fixture=bicep_curl_10reps&speed=4'))
    await vi.advanceTimersByTimeAsync(3000) // t=12 秒：做到第 4 下
    expect(session.getSnapshot().count).toBe(4)
    session.suspend()
    await vi.advanceTimersByTimeAsync(5000)
    expect(session.getSnapshot()).toMatchObject({ state: 'reconnecting', count: 4 })
    session.resume(stream)
    expect(fed.at(-1)).toMatchObject({ type: 'hello', resumed: true, set: 1, count: 4 })
    expect(session.getSnapshot()).toMatchObject({ state: 'live', count: 4 })
    await vi.advanceTimersByTimeAsync(6000)
    expect(session.getSnapshot()).toMatchObject({ state: 'ended', count: 10, endReason: 'set_end' })
    expect(session.stats()?.reconnects).toBe(1)
  })
})
