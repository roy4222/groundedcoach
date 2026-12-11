import { afterAll, afterEach, describe, expect, it } from 'vitest'
import { on, type AppEvents } from '@/lib/events'
import { INITIAL_SNAPSHOT, type LiveSnapshot } from '../useLiveSession'
import { handOffRest } from './rest_handoff'

const got: AppEvents['set_end'][] = []
const off = on('set_end', (payload) => got.push(payload))
afterEach(() => {
  got.length = 0
})
afterAll(off)

const ended = (patch: Partial<LiveSnapshot>): LiveSnapshot => ({
  ...INITIAL_SNAPSHOT,
  state: 'ended',
  setNo: 1,
  count: 10,
  endReason: 'set_end',
  sessionId: 's1',
  ...patch,
})

describe('交給休息倒數（D8a1 的 set_end 事件）', () => {
  it('後端說一組做完：發一次 set_end（動作、次數）；同一組再呼叫不重發', () => {
    let last = handOffRest(ended({}), 'bicep_curl', 0)
    last = handOffRest(ended({}), 'bicep_curl', last)
    expect(got).toEqual([{ exercise: 'bicep_curl', reps: 10 }])
    expect(last).toBe(1)
  })

  it('下一組做完再發一次', () => {
    const last = handOffRest(ended({}), 'bicep_curl', 0)
    handOffRest(ended({ setNo: 2, count: 8 }), 'bicep_curl', last)
    expect(got).toEqual([
      { exercise: 'bicep_curl', reps: 10 },
      { exercise: 'bicep_curl', reps: 8 },
    ])
  })

  it.each(['stopped', 'lost', 'discarded', 'error'] as const)('結束原因是 %s：不發', (endReason) => {
    expect(handOffRest(ended({ endReason }), 'bicep_curl', 0)).toBe(0)
    expect(got).toEqual([])
  })

  it('還在做（live）：不發', () => {
    handOffRest({ ...ended({}), state: 'live', endReason: null }, 'bicep_curl', 0)
    expect(got).toEqual([])
  })
})
