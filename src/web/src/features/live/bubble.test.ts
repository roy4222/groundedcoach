import { describe, expect, it } from 'vitest'
import { MID } from '@/lib/coach/cues'
import type { CoachSay } from '@/lib/coach/live'
import { pick } from '@/lib/i18n'
import { bubbleLine, midAlert, type BubbleInput } from './bubble'
import strings from './strings'

const say = (n: number, over: Partial<CoachSay> = {}): CoachSay => ({ n, tone: 'fix', kind: 'fix', text: '放下太快了，慢慢放、控制住', rule: 'slow_lower', streak: 0, ...over })
const base = (over: Partial<BubbleInput> = {}): BubbleInput => ({ say: null, reps: 0, setOver: false, stoppedEmpty: false, coach: { phase: 'idle' }, t: pick(strings, 'zh'), lang: 'zh', ...over })

describe('泡泡那一句（ROY-796：綁定第幾下、模型還沒回時寫判斷中）', () => {
  it('每一下的那一句前面帶「第 N 下：」（英文 Rep N:）', () => {
    expect(bubbleLine(base({ say: say(3), reps: 3 }))).toMatchObject({ kind: 'fix', tone: 'fix', text: '第 3 下：放下太快了，慢慢放、控制住' })
    expect(bubbleLine(base({ say: say(2, { text: 'Nice', kind: 'praise', tone: 'ok' }), reps: 2, t: pick(strings, 'en'), lang: 'en' })).text).toBe('Rep 2: Nice')
  })

  it('最新那一下還在等模型：「第 N 下：判斷中…」，不留著前一下的稱讚', () => {
    const line = bubbleLine(base({ say: say(1, { text: '漂亮', kind: 'praise', tone: 'ok' }), reps: 2, judging: 2 }))
    expect(line).toEqual({ tone: 'info', kind: 'judging', text: '第 2 下：判斷中…' })
    expect(bubbleLine(base({ reps: 1, judging: 1, t: pick(strings, 'en'), lang: 'en' })).text).toBe('Rep 1: Checking…')
  })

  it('暫停、還沒按 Start、這組做完：照舊優先，不顯示判斷中', () => {
    expect(bubbleLine(base({ reps: 1, judging: 1, paused: true })).kind).toBe('paused')
    expect(bubbleLine(base({ reps: 1, judging: 1, ready: true })).kind).toBe('ready')
    expect(bubbleLine(base({ reps: 1, judging: 1, setOver: true, stoppedEmpty: true })).kind).toBe('stopped')
  })

  it('趨勢句（ROY-796 C）也帶第幾下', () => {
    expect(bubbleLine(base({ say: say(3, { kind: 'trend', tone: 'ok', text: '最近放得有點快，下一下慢慢放就好', trend: 'faster' }), reps: 3 })).text).toBe('第 3 下：最近放得有點快，下一下慢慢放就好')
  })
})

/** ROY-796 A：做到一半的提醒放在泡泡下面的小字（不換掉上一下的那一句），帶第幾下；這一下結算了、暫停、這組做完就收起來。 */
describe('做到一半的提醒（泡泡下面的小提示）', () => {
  const alert = { n: 2, rule: 'upper_arm_still' as const }
  it('做到一半（第 2 下還沒結算）：「第 2 下：手肘別往前」（cues.ts 的 mid 句，沒有數字）', () => {
    expect(midAlert({ alert, reps: 1, exercise: 'bicep_curl', setOver: false, paused: false, t: pick(strings, 'zh'), lang: 'zh' })).toEqual({ n: 2, rule: 'upper_arm_still', text: `第 2 下：${MID.bicep_curl.upper_arm_still!.zh}` })
    expect(midAlert({ alert, reps: 1, exercise: 'bicep_curl', setOver: false, paused: false, t: pick(strings, 'en'), lang: 'en' })?.text).toBe(`Rep 2: ${MID.bicep_curl.upper_arm_still!.en}`)
  })
  it('這一下結算了、暫停、這組做完、沒有提醒：不顯示', () => {
    const t = pick(strings, 'zh')
    expect(midAlert({ alert, reps: 2, exercise: 'bicep_curl', setOver: false, paused: false, t, lang: 'zh' })).toBeNull()
    expect(midAlert({ alert, reps: 1, exercise: 'bicep_curl', setOver: false, paused: true, t, lang: 'zh' })).toBeNull()
    expect(midAlert({ alert, reps: 1, exercise: 'bicep_curl', setOver: true, paused: false, t, lang: 'zh' })).toBeNull()
    expect(midAlert({ alert: null, reps: 1, exercise: 'bicep_curl', setOver: false, paused: false, t, lang: 'zh' })).toBeNull()
  })
})
