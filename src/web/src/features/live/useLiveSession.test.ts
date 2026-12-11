import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import fiveCues from './fixtures/five_cues.json'
import tenReps from './fixtures/ten_reps.json'
import { TimelineSchema, type FeedEvent, type Timeline } from './protocol'
import fixtureTransport from './transports/fixture'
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

const TEN = TimelineSchema.parse(tenReps)
const FIVE = TimelineSchema.parse(fiveCues)
const stream = {} as MediaStream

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

const asInputs = (timeline: Timeline, offset = 0): SessionInput[] =>
  timeline.events.map(({ at_ms, event }) => ({ type: 'event', event, at: offset + at_ms }))

describe('狀態機照範例時間軸走', () => {
  it('ten_reps：idle → connecting → live → ended，次數 10、帶 session_id', () => {
    const { s, states } = run([{ type: 'start', at: 0 }, ...asInputs(TEN)])
    expect(states).toEqual(['idle', 'connecting', 'live', 'ended'])
    expect(s).toMatchObject({ count: 10, endReason: 'set_end', sessionId: 'sess_live_demo_0001', liveId: 'live_demo_0001' })
    expect(s.cuesShown).toBe(3)
    expect(s.cuesDropped).toBe(0)
  })

  it('斷線事件進 reconnecting；重連後收到 hello 回到 live，次數接著算', () => {
    const half = TEN.events.findIndex((e) => e.event.type === 'rep_counted' && e.event.count === 5)
    const before = asInputs({ ...TEN, events: TEN.events.slice(0, half + 1) })
    const after = asInputs({ ...TEN, events: TEN.events.slice(half + 1) })
    const { s, states } = run([
      { type: 'start', at: 0 },
      ...before,
      { type: 'event', event: { type: 'link_lost', reason: 'closed' }, at: 8000 },
      { type: 'tick', at: 8000 + RECONNECT_LIMIT_MS }, // 剛好 10 秒：還不結束
      { type: 'event', event: { type: 'hello', live_id: 'live_demo_0001b' }, at: 8000 + RECONNECT_LIMIT_MS },
      ...after,
    ])
    expect(states).toEqual(['idle', 'connecting', 'live', 'reconnecting', 'live', 'ended'])
    expect(s.count).toBe(10)
    expect(s.reconnectingSince).toBeNull()
  })

  it('reconnecting 超過 10 秒就結束（connection lost）', () => {
    const { s, states } = run([
      { type: 'start', at: 0 },
      { type: 'event', event: { type: 'hello', live_id: 'x' }, at: 100 },
      { type: 'event', event: { type: 'link_lost', reason: 'heartbeat' }, at: 1000 },
      { type: 'event', event: { type: 'link_lost', reason: 'closed' }, at: 5000 }, // 重連又失敗：從第一次斷線起算
      { type: 'tick', at: 1000 + RECONNECT_LIMIT_MS + 1 },
    ])
    expect(states).toEqual(['idle', 'connecting', 'live', 'reconnecting', 'ended'])
    expect(s.endReason).toBe('lost')
  })

  it('按停止：ended（stopped）；結束後的事件不改狀態', () => {
    const { s, states } = run([
      { type: 'start', at: 0 },
      { type: 'event', event: { type: 'hello', live_id: 'x' }, at: 100 },
      { type: 'event', event: { type: 'rep_counted', count: 2 }, at: 200 },
      { type: 'stop', at: 300 },
      { type: 'event', event: { type: 'rep_counted', count: 3 }, at: 400 },
    ])
    expect(states).toEqual(['idle', 'connecting', 'live', 'ended'])
    expect(s).toMatchObject({ endReason: 'stopped', count: 2 })
  })

  it('還沒開始（idle）收到的事件不理', () => {
    const { s } = run(asInputs(TEN))
    expect(s).toBe(INITIAL_SNAPSHOT)
  })

  it('切到背景進 reconnecting；開始下一組時次數、提示歸零', () => {
    const { s } = run([
      { type: 'start', at: 0 },
      ...asInputs(TEN),
      { type: 'start', at: 30_000 },
      { type: 'event', event: { type: 'hello', live_id: 'y' }, at: 30_100 },
      { type: 'suspend', at: 31_000 },
    ])
    expect(s).toMatchObject({ state: 'reconnecting', setNo: 2, count: 0, cuesShown: 0, reconnectingSince: 31_000 })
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
    const { forwarded } = run([{ type: 'start', at: 0 }, ...asInputs(TEN)])
    expect(forwarded.filter((e) => e.type === 'cue')).toHaveLength(3)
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

  it('假傳輸重播 ten_reps：狀態依序走完、cues 收到 3 則、結束時關掉傳輸', async () => {
    const created: LiveTransport[] = []
    const session = createLiveSession({
      now: () => Date.now(),
      createTransport: () => {
        const t = fixtureTransport.create(params('fixture=ten_reps'))
        const stop = vi.spyOn(t, 'stop')
        created.push(Object.assign(t, { stop }))
        return t
      },
    })
    const states: string[] = []
    session.subscribe(() => states.push(session.getSnapshot().state))
    const fed: FeedEvent[] = []
    session.feed.subscribe((e) => fed.push(e))

    session.start(stream)
    expect(session.getSnapshot().state).toBe('connecting')
    await vi.advanceTimersByTimeAsync(20_000)

    expect([...new Set(states)]).toEqual(['connecting', 'live', 'ended'])
    expect(session.getSnapshot()).toMatchObject({ count: 10, endReason: 'set_end' })
    expect(fed.filter((e) => e.type === 'cue')).toHaveLength(3)
    expect(created[0]!.stop).toHaveBeenCalledTimes(1)
    expect(session.stats()?.eventsReceived).toBeGreaterThan(10)
  })

  it('suspend 停掉傳輸；resume 開新的傳輸，收到 hello 回到 live', async () => {
    let made = 0
    const session = createLiveSession({
      now: () => Date.now(),
      createTransport: () => {
        made += 1
        return fixtureTransport.create(params('fixture=ten_reps&speed=1'))
      },
    })
    session.start(stream)
    await vi.advanceTimersByTimeAsync(2000)
    expect(session.getSnapshot().state).toBe('live')
    session.suspend()
    expect(session.getSnapshot().state).toBe('reconnecting')
    await vi.advanceTimersByTimeAsync(3000)
    session.resume(stream)
    expect(made).toBe(2)
    await vi.advanceTimersByTimeAsync(1000)
    expect(session.getSnapshot().state).toBe('live')
  })

  it('背景超過 10 秒才回來：直接結束，不再開傳輸', async () => {
    let made = 0
    const session = createLiveSession({
      now: () => Date.now(),
      createTransport: () => {
        made += 1
        return fixtureTransport.create(params(''))
      },
    })
    session.start(stream)
    await vi.advanceTimersByTimeAsync(1000)
    session.suspend()
    vi.setSystemTime(Date.now() + RECONNECT_LIMIT_MS + 5000) // 背景時計時器不跑：只動時鐘
    session.resume(stream)
    expect(session.getSnapshot()).toMatchObject({ state: 'ended', endReason: 'lost' })
    expect(made).toBe(1)
  })
})
