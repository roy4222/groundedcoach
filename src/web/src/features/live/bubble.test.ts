import { describe, expect, it } from 'vitest'
import type { CoachSay } from '@/lib/coach/live'
import { pick } from '@/lib/i18n'
import { bubbleLine, type BubbleInput } from './bubble'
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
})
