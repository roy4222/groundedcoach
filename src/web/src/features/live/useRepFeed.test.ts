import { describe, expect, it, vi } from 'vitest'
import type { ModelRep } from '@/lib/coach/live'
import { EXERCISES } from '@/lib/live/exercises'
import type { CheckId, LiveAnalysis, Outcome, Rep } from '@/lib/live/types'
import { createRepFeed, type RepFeed, type RepEvent } from './useRepFeed'

/** 彎舉的一下：下放太快（slow_lower）照 slow 給，其他項都通過。 */
function rep(i: number, slow: Outcome): Rep {
  return { start: i * 3, top: i * 3 + 1, end: i * 3 + 2, checks: EXERCISES.bicep_curl.checks.map((c) => ({ ...c, value: c.limit, outcome: c.id === 'slow_lower' ? slow : 'ok' })), score: 100 }
}
const snap = (reps: Rep[]) => ({ analysis: { reps } as unknown as LiveAnalysis, now: (reps.at(-1)?.end ?? 0) + 0.5 })

/** 手動控制每一下的模型結果：answers[n] 是第 n 下的 resolve；notAsked 裡的那幾下不問模型（這組遇過 404、第 31 下以後）。 */
function harness(opts: { ask?: boolean; notAsked?: number[] } = {}) {
  const answers = new Map<number, (m: ModelRep | null) => void>()
  const feeds: RepFeed[] = []
  const said: RepEvent[] = []
  const onSetReset = vi.fn()
  const core = createRepFeed({
    exercise: 'bicep_curl',
    lang: 'zh',
    ask: opts.ask === false ? undefined : (n) => (opts.notAsked?.includes(n) ? null : new Promise<ModelRep | null>((ok) => answers.set(n, ok))),
    onSetReset,
    onChange: (f, s) => {
      feeds.push(f)
      if (s) said.push(s)
    },
    now: () => 1000,
  })
  return { core, answers, feeds, said, onSetReset, last: () => feeds.at(-1)! }
}
const tick = () => new Promise((ok) => setTimeout(ok, 0))

describe('每一下的事件：等模型（ROY-781 第 3a 階段）', () => {
  it('不問模型：結算時馬上有那一句（和第 1 階段一樣）', () => {
    const h = harness({ ask: false })
    h.core.update(snap([rep(0, 'fix')]))
    expect(h.last().pop).toMatchObject({ n: 1, waited: false, say: { tone: 'fix', kind: 'fix' } })
    expect(h.last().verdicts).toEqual([{ pending: false, model: null, waited: false, settledAt: 1000, judgedAt: 1000, source: 'rule-only' }])
  })

  it('問模型：次數先跳（say 是 null、pending），結果回來才講；規則說錯、模型說對 → 綠、稱讚', async () => {
    const h = harness()
    h.core.update(snap([rep(0, 'fix')]))
    expect(h.last().pop).toMatchObject({ n: 1, waited: true, say: null })
    expect(h.last().verdicts).toEqual([{ pending: true, model: null, waited: true, settledAt: 1000, judgedAt: null, source: null }])
    expect(h.said).toEqual([])
    h.answers.get(1)!({ slow_lower: 'ok' })
    await tick()
    expect(h.last().pop).toMatchObject({ n: 1, say: { tone: 'ok', kind: 'praise' } })
    expect(h.last().verdicts).toEqual([{ pending: false, model: { slow_lower: 'ok' }, waited: true, settledAt: 1000, judgedAt: 1000, source: 'model' }])
    expect(h.said.map((e) => e.say?.tone)).toEqual(['ok'])
  })

  it('沒有模型結果（逾時、出錯）：照規則', async () => {
    const h = harness()
    h.core.update(snap([rep(0, 'fix')]))
    h.answers.get(1)!(null)
    await tick()
    expect(h.last().say).toMatchObject({ n: 1, say: { tone: 'fix' } })
  })

  it('照下數依序講：第 2 下先回來，等第 1 下回來才依序餵給教練（同一次只回報最後一句）', async () => {
    const h = harness()
    h.core.update(snap([rep(0, 'ok')]))
    h.core.update(snap([rep(0, 'ok'), rep(1, 'ok')]))
    h.answers.get(2)!({ slow_lower: 'ok' })
    await tick()
    expect(h.said).toEqual([])
    expect(h.last().verdicts.map((v) => v.pending)).toEqual([true, false])
    h.answers.get(1)!({ slow_lower: 'ok' })
    await tick()
    expect(h.said.map((e) => e.n)).toEqual([2])
    expect(h.last().say?.say?.streak, '第 1 下先餵、第 2 下接著（連續做對 2 下）').toBe(2)
    expect(h.last().verdicts.map((v) => v.pending)).toEqual([false, false])
  })

  it('長句只算兩邊都說錯的那幾下：中間一下只有規則說錯（模型說對），連錯就斷掉', async () => {
    const both = harness()
    const reps = [rep(0, 'fix'), rep(1, 'fix'), rep(2, 'fix')]
    for (let i = 1; i <= 3; i++) {
      both.core.update(snap(reps.slice(0, i)))
      both.answers.get(i)!({ slow_lower: 'fix' })
      await tick()
    }
    expect(both.said.map((e) => e.say?.kind)).toEqual(['fix', 'long', 'fix'])

    const one = harness()
    const models: ModelRep[] = [{ slow_lower: 'fix' }, { slow_lower: 'ok' }, { slow_lower: 'fix' }]
    for (let i = 1; i <= 3; i++) {
      one.core.update(snap(reps.slice(0, i)))
      one.answers.get(i)!(models[i - 1])
      await tick()
    }
    expect(one.said.map((e) => e.say?.kind)).toEqual(['fix', 'praise', 'fix'])
  })

  it('這組結束（次數歸零）：換新的 set_key；還沒回的那一下不再講，中央次數收起來', async () => {
    const h = harness()
    h.core.update(snap([rep(0, 'ok')]))
    h.core.update(snap([]))
    expect(h.onSetReset).toHaveBeenCalledTimes(1)
    expect(h.last()).toMatchObject({ pop: null, verdicts: [] })
    h.answers.get(1)!({ slow_lower: 'ok' })
    await tick()
    expect(h.said).toEqual([])
  })

  /**
   * 中央的次數（ROY-793，#127 審查 P2-5b）：顏色一知道就給（tone），不用等教練依序講到這一下。
   * 以前沒問模型的那一下卡在前一下後面時先是中性（say 還是 null），前一下回來才變色，動畫從頭再彈一次。
   */
  it('前一下還在等、後一下沒問模型：後一下一開始就是照規則的顏色（不先中性），前一下回來也不變', async () => {
    const h = harness({ notAsked: [2] })
    h.core.update(snap([rep(0, 'ok')]))
    expect(h.last().pop).toMatchObject({ n: 1, waited: true, tone: null })
    h.core.update(snap([rep(0, 'ok'), rep(1, 'fix')]))
    expect(h.last().pop).toMatchObject({ n: 2, waited: false, tone: 'fix', say: null })
    h.answers.get(1)!({ slow_lower: 'ok' })
    await tick()
    expect(h.last().pop).toMatchObject({ n: 2, waited: false, tone: 'fix', say: { tone: 'fix' } })
  })

  it('後一下自己的結果先回來（前一下還在等）：後一下馬上變色，教練那一句照樣等前一下', async () => {
    const h = harness()
    h.core.update(snap([rep(0, 'ok')]))
    h.core.update(snap([rep(0, 'ok'), rep(1, 'fix')]))
    expect(h.last().pop).toMatchObject({ n: 2, waited: true, tone: null })
    h.answers.get(2)!({ slow_lower: 'ok' })
    await tick()
    expect(h.last().pop).toMatchObject({ n: 2, waited: true, tone: 'ok', say: null })
    expect(h.said).toEqual([])
    h.answers.get(1)!(null)
    await tick()
    expect(h.last().pop).toMatchObject({ n: 2, tone: 'ok', say: { tone: 'ok' } })
    expect(h.said.map((e) => e.n)).toEqual([2])
  })
})

/**
 * ROY-796（Boss 12/14 07:33）：模型還沒回時不先稱讚（judging＝泡泡寫「第 N 下：判斷中…」），每一句都綁定第幾下，
 * 晚到的結果只管它自己那一下；每一下記下定案時間和定案的依據（主腦量延遲用：data-judged-at、data-judge-source）。
 */
describe('判斷中、定案時間與依據（ROY-796）', () => {
  function clocked(notAsked: number[] = []) {
    let t = 1000
    const answers = new Map<number, (m: ModelRep | null) => void>()
    const feeds: RepFeed[] = []
    const said: RepEvent[] = []
    const core = createRepFeed({
      exercise: 'bicep_curl',
      lang: 'zh',
      ask: (n) => (notAsked.includes(n) ? null : new Promise<ModelRep | null>((ok) => answers.set(n, ok))),
      onChange: (f, s) => {
        feeds.push(f)
        if (s) said.push(s)
      },
      now: () => t,
    })
    return { core, answers, said, last: () => feeds.at(-1)!, at: (ms: number) => void (t = ms) }
  }

  it('問模型的那一下：結果回來之前 judging＝這一下、沒有任何一句；回來才講，judging 清掉', async () => {
    const h = clocked()
    h.core.update(snap([rep(0, 'ok')]))
    expect(h.last().judging).toBe(1)
    expect(h.last().say).toBeNull()
    h.answers.get(1)!({ slow_lower: 'ok' })
    await tick()
    expect(h.last().judging).toBeNull()
    expect(h.last().say).toMatchObject({ n: 1, say: { n: 1, kind: 'praise' } })
  })

  it('不問模型的那一下：結算時就定案（不出現判斷中），依據 rule-only，定案時間＝結算時間', () => {
    const h = clocked([1])
    h.at(1234)
    h.core.update(snap([rep(0, 'fix')]))
    expect(h.last().judging).toBeNull()
    expect(h.last().verdicts[0]).toMatchObject({ pending: false, source: 'rule-only', settledAt: 1234, judgedAt: 1234 })
    expect(h.last().pop).toMatchObject({ source: 'rule-only', judgedAt: 1234 })
  })

  it('模型回了＝model、沒回或逾時＝rule-timeout；定案時間是結果回來的那一刻', async () => {
    const h = clocked()
    h.at(1000)
    h.core.update(snap([rep(0, 'fix')]))
    expect(h.last().verdicts[0]).toMatchObject({ pending: true, waited: true, source: null, judgedAt: null })
    h.at(1800)
    h.answers.get(1)!({ slow_lower: 'fix' })
    await tick()
    expect(h.last().verdicts[0]).toMatchObject({ pending: false, source: 'model', settledAt: 1000, judgedAt: 1800 })
    h.at(4000)
    h.core.update(snap([rep(0, 'fix'), rep(1, 'fix')]))
    h.at(5500)
    h.answers.get(2)!(null)
    await tick()
    expect(h.last().verdicts[1]).toMatchObject({ pending: false, source: 'rule-timeout', settledAt: 4000, judgedAt: 5500 })
  })

  it('最新那一下還在等（前一下已經講了）：judging 是最新那一下，泡泡不留著前一下的稱讚', async () => {
    const h = clocked()
    h.core.update(snap([rep(0, 'ok')]))
    h.answers.get(1)!({ slow_lower: 'ok' })
    await tick()
    h.core.update(snap([rep(0, 'ok'), rep(1, 'fix')]))
    expect(h.last().judging).toBe(2)
    expect(h.last().say?.n).toBe(1)
  })

  it('結果晚到、順序顛倒：每一下只套自己的結果，講的那一句帶自己的下數', async () => {
    const h = clocked()
    h.core.update(snap([rep(0, 'fix')]))
    h.core.update(snap([rep(0, 'fix'), rep(1, 'fix')]))
    // 第 2 下先回「對」、第 1 下後回「錯」：不能互相套錯
    h.answers.get(2)!({ slow_lower: 'ok' })
    await tick()
    h.answers.get(1)!({ slow_lower: 'fix' })
    await tick()
    expect(h.last().verdicts.map((v) => v.model)).toEqual([{ slow_lower: 'fix' }, { slow_lower: 'ok' }])
    expect(h.last().say).toMatchObject({ n: 2, say: { n: 2, tone: 'ok' } })
    expect(h.said.map((e) => [e.n, e.say?.n, e.say?.tone])).toEqual([[2, 2, 'ok']])
  })
})

/**
 * ROY-796 第 2 個 PR：
 * - B：做到一半的這一下過了到位（analysis.pending.pastTop）就叫 peak 一次（第 n 下＝已結算的下數＋1），
 *   送出去的時間記在這一下（結算後小卡的 data-peak-sent-at）。
 * - A：做到一半就看得出來的檢查一超過門檻就提醒（feed.alert），同一下同一條只提醒一次，換組清掉。
 */
describe('最高點先送幀、做到一半的提醒（ROY-796 第 2 個 PR）', () => {
  type Pending = NonNullable<LiveAnalysis['pending']>
  const mid = (fix: CheckId[] = []): Pending['checks'] =>
    EXERCISES.bicep_curl.checks.filter((c) => c.id === 'upper_arm_still' || c.id === 'body_still').map((c) => ({ ...c, value: 1, outcome: fix.includes(c.id) ? 'fix' : 'ok' }))
  const going = (reps: Rep[], p: Partial<Pending>) => ({
    analysis: { reps, pending: { start: 10, top: null, pastTop: false, checks: mid(), ...p } } as unknown as LiveAnalysis,
    now: 11.5,
  })
  function peaked() {
    let t = 500
    const peaks: [number, { start: number; top: number; now: number }][] = []
    const feeds: RepFeed[] = []
    const core = createRepFeed({
      exercise: 'bicep_curl',
      lang: 'zh',
      ask: () => null,
      peak: (n, p) => (peaks.push([n, p]), true),
      onChange: (f) => feeds.push(f),
      now: () => t,
    })
    return { core, peaks, feeds, last: () => feeds.at(-1)!, at: (ms: number) => void (t = ms) }
  }

  it('B：還沒過到位不送；過了到位送一次（第 1 下，帶起點、到位、現在的時間），之後重算不再送', () => {
    const h = peaked()
    h.core.update(going([], { top: 11, pastTop: false }))
    expect(h.peaks).toEqual([])
    h.at(600)
    h.core.update(going([], { top: 11, pastTop: true }))
    h.core.update(going([], { top: 11, pastTop: true }))
    expect(h.peaks).toEqual([[1, { start: 10, top: 11, now: 11.5 }]])
  })

  it('B：已經結算 1 下時做到一半的是第 2 下；結算後小卡帶 peak 送出的時間，沒送的那一下沒有', () => {
    const h = peaked()
    h.core.update(snap([rep(0, 'ok')]))
    expect(h.last().verdicts[0].peakSentAt).toBeUndefined()
    h.at(700)
    h.core.update(going([rep(0, 'ok')], { top: 4, pastTop: true }))
    expect(h.peaks.map(([n]) => n)).toEqual([2])
    h.at(900)
    h.core.update(snap([rep(0, 'ok'), rep(1, 'ok')]))
    expect(h.last().verdicts[1]).toMatchObject({ peakSentAt: 700, settledAt: 900 })
  })

  it('B：peak 沒送出去（回 false）不記時間；換組後同一個下數重新算', () => {
    let sent = false
    const feeds: RepFeed[] = []
    const calls: number[] = []
    const core = createRepFeed({ exercise: 'bicep_curl', lang: 'zh', ask: () => null, peak: (n) => (calls.push(n), sent), onChange: (f) => feeds.push(f), now: () => 1 })
    core.update(going([], { top: 11, pastTop: true }))
    core.update(snap([rep(0, 'ok')]))
    expect(feeds.at(-1)!.verdicts[0].peakSentAt).toBeUndefined()
    core.update(snap([]))
    sent = true
    core.update(going([], { top: 11, pastTop: true }))
    expect(calls).toEqual([1, 1])
  })

  it('A：做到一半上臂晃超過門檻 → 提醒第 1 下的那一條；同一下同一條不重複；做對不提醒；換組清掉', () => {
    const h = peaked()
    h.core.update(going([], {}))
    expect(h.last()?.alert ?? null).toBeNull()
    h.core.update(going([], { checks: mid(['upper_arm_still']) }))
    expect(h.last().alert).toMatchObject({ n: 1, rule: 'upper_arm_still' })
    const count = h.feeds.length
    h.core.update(going([], { checks: mid(['upper_arm_still']) }))
    expect(h.feeds.length, '同一下同一條只提醒一次（不再通知）').toBe(count)
    h.core.update(going([], { checks: mid(['upper_arm_still', 'body_still']) }))
    expect(h.last().alert).toMatchObject({ n: 1, rule: 'body_still' })
    h.core.update(going([rep(0, 'ok')], { checks: mid() }))
    expect(h.last().alert, '第 2 下做對：提醒還是第 1 下的（畫面上第 1 下結算後就不顯示）').toMatchObject({ n: 1 })
    h.core.update(snap([]))
    expect(h.last().alert).toBeNull()
  })
})
