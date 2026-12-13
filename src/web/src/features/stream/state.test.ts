import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { LiveEventTimeline, type LiveEvent } from '@contracts/live'
import { wsUrl } from './connection'
import { INITIAL, reduce, type StreamState } from './state'

/** 合約的範例時間軸（`contracts/fixtures/live_event/`），先照合約驗過再餵。 */
function timeline(name: string): LiveEvent[] {
  const raw: unknown = JSON.parse(readFileSync(new URL(`../../../../../contracts/fixtures/live_event/${name}`, import.meta.url), 'utf8'))
  return LiveEventTimeline.parse(raw)
}

const run = (events: LiveEvent[], from: StreamState = { ...INITIAL, status: 'connecting' }) => events.reduce(reduce, from)

describe('reduce：照合約的時間軸疊出畫面狀態', () => {
  it('彎舉 10 下：數到 10、一組存好、報告好了、最後已結束', () => {
    const events = timeline('bicep_curl_10reps.json')
    const s = run(events)
    expect(s.status).toBe('closed')
    expect(s.closed).toBe('stopped')
    expect(s.sets).toEqual([{ set: 1, count: 10, sessionId: 'demo-live-bicep-0001', ending: 'idle', report: true }])
    expect(s.set).toBe(2)
    expect(s.count).toBe(0)
    expect(s.kp).toBeNull()
    expect(s.seen).toMatchObject({ hello: 1, rep_counted: 10, keypoints: 2, set_end: 1, report_ready: 1, closed: 1 })
  })

  it('一路看狀態：hello 前連線中 → 即時；骨架 17 點；次數跟著 rep_counted', () => {
    const events = timeline('bicep_curl_10reps.json')
    const at = (n: number) => run(events.slice(0, n))
    expect(run([]).status).toBe('connecting')
    expect(at(1).status).toBe('live')
    const kpAt = events.findIndex((e) => e.type === 'keypoints') + 1
    expect(at(kpAt).kp).toHaveLength(17)
    const third = events.findIndex((e) => e.type === 'rep_counted' && e.count === 3) + 1
    expect(at(third).count).toBe(3)
    const cueAt = events.findIndex((e) => e.type === 'cue') + 1
    expect(at(cueAt).cue).toEqual({ rep: 5, text: { en: 'Keep your body still; move only at the elbow', zh: '身體不要擺，只動手肘' } })
  })

  it('斷線續接、丟掉的一組：卡住 → 續接回到即時（帶目前次數）→ 下數太少沒存', () => {
    const events = timeline('ws_resume_discarded.json')
    const stalledAt = events.findIndex((e) => e.type === 'stalled') + 1
    const s1 = run(events.slice(0, stalledAt))
    expect(s1.status).toBe('stalled')
    expect(s1.error).toBe('bad_frame')
    const resumed = events.findIndex((e) => e.type === 'hello' && e.resumed) + 1
    const s2 = run(events.slice(0, resumed))
    expect(s2.status).toBe('live')
    expect(s2.count).toBe(1)
    const s3 = run(events)
    expect(s3.sets).toEqual([{ set: 1, count: 1, sessionId: null, ending: 'too_few_reps', report: false }])
    expect(s3.status).toBe('closed')
    expect(s3.closed).toBe('idle')
  })

  it('卡住後又收到骨架或次數：回到即時；結束後的事件不改畫面', () => {
    const live: StreamState = { ...INITIAL, status: 'stalled' }
    expect(reduce(live, { type: 'keypoints', seq: 9, t: 9, kp: Array.from({ length: 17 }, () => [0.5, 0.5, 0.9] as [number, number, number]), timing: null }).status).toBe('live')
    expect(reduce(live, { type: 'rep_counted', seq: 9, t: 9, set: 1, count: 1, timing: null }).status).toBe('live')
    const closed: StreamState = { ...INITIAL, status: 'closed' }
    const after = reduce(closed, { type: 'rep_counted', seq: 9, t: 9, set: 1, count: 1, timing: null })
    expect(after.status).toBe('closed')
    expect(after.count).toBe(0)
  })

  it('漏掉 set_end（斷線期間）只收到 report_ready：照樣有一列可以看報告', () => {
    const s = reduce({ ...INITIAL, status: 'live' }, { type: 'report_ready', seq: 5, t: 5, set: 1, session_id: 'abc' })
    expect(s.sets).toEqual([{ set: 1, count: null, sessionId: 'abc', ending: null, report: true }])
  })
})

describe('wsUrl', () => {
  const page = { protocol: 'https:', host: 'coach.example.com' }
  it('同源（apiBase 空字串）：用頁面的位址，https → wss', () => {
    expect(wsUrl('', 'abcdefghijklmnop', page)).toBe('wss://coach.example.com/api/live/ws?live_id=abcdefghijklmnop')
  })
  it('有 apiBase：http → ws，保留路徑前綴', () => {
    expect(wsUrl('http://127.0.0.1:8080', 'id_0123456789abcdef', page)).toBe('ws://127.0.0.1:8080/api/live/ws?live_id=id_0123456789abcdef')
    expect(wsUrl('https://pi.example.com/gc', 'id_0123456789abcdef', page)).toBe('wss://pi.example.com/gc/api/live/ws?live_id=id_0123456789abcdef')
  })
})
