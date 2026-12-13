import { describe, expect, it } from 'vitest'
import { JUDGE_WAIT_MS, judgeWaitMs } from './repJudge'

/** ROY-793（#127 審查 P2-1）：e2e 用 `?judgeWait=` 放寬等模型的時間，正式建置一律 1.5 秒。 */
describe('等模型多久（?judgeWait）', () => {
  it('正式建置：不管網址帶什麼都是 1.5 秒', () => {
    expect(JUDGE_WAIT_MS).toBe(1500)
    expect(judgeWaitMs('8000', false)).toBe(1500)
    expect(judgeWaitMs(null, false)).toBe(1500)
  })
  it('開發模式：照網址（1–10000 毫秒），沒帶或不合理就 1.5 秒', () => {
    expect(judgeWaitMs('8000', true)).toBe(8000)
    expect(judgeWaitMs('1500', true)).toBe(1500)
    expect(judgeWaitMs(null, true)).toBe(1500)
    for (const bad of ['', 'abc', '0', '-5', '60000', 'Infinity']) expect(judgeWaitMs(bad, true), bad).toBe(1500)
  })
})
