import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { Report as ReportSchema } from '@contracts/report'
import allVerified from '../../../../../contracts/fixtures/report/all_verified.json'
import { analyze } from '@/lib/live/engine'
import { EXERCISES } from '@/lib/live/exercises'
import type { CheckId, CheckResult, Outcome, Rep } from '@/lib/live/types'
import { createRepCoach, fixLine, MAX_LONG_PER_SET, repTone, setSummary, setSummaryVoice, tempoOf, templateLongAdvice, type LongAdvice } from './live'

/** 彎舉的一下：沒給的規則都通過；給了 [outcome, value] 的照給的。 */
function curl(over: Partial<Record<CheckId, [Outcome, number | null]>> = {}): Rep {
  const ok: Record<string, number> = { min_angle: 45, max_angle: 175, upper_arm_swing: 10, trunk_sway: 3, eccentric_sec: 1.5 }
  const checks = EXERCISES.bicep_curl.checks.map((spec): CheckResult => {
    const [outcome, value] = over[spec.id] ?? ['ok', ok[spec.metric]]
    return { ...spec, value, outcome }
  })
  return { start: 0, top: 1, end: 2, checks, score: 100 }
}
const fast = (sec: number) => curl({ slow_lower: ['fix', sec] })
const unseen = () => curl(Object.fromEntries(EXERCISES.bicep_curl.checks.map((c) => [c.id, ['unknown', null]])))
/** 句子裡不能有數字（秒數、角度都不寫，12/13 Boss 定案） */
const NO_DIGITS = /^[^0-9０-９°]*$/

describe('repTone：這一下的顏色', () => {
  it('全部通過＝ok；有一條要改＝fix；每條都看不到＝unseen；部分看不到但其他通過＝ok', () => {
    expect(repTone(curl())).toBe('ok')
    expect(repTone(fast(0.5))).toBe('fix')
    expect(repTone(unseen())).toBe('unseen')
    expect(repTone(curl({ body_still: ['unknown', null] }))).toBe('ok')
  })
})

describe('createRepCoach：每一下挑一句', () => {
  it('做對：一句簡短的稱讚，幾句輪流用', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const says = [1, 2, 3].map((n) => coach.next(curl(), n))
    expect(says.map((s) => [s.kind, s.tone])).toEqual([
      ['praise', 'ok'],
      ['praise', 'ok'],
      ['praise', 'ok'],
    ])
    expect(says.map((s) => s.text)).toEqual(['漂亮', '很穩', '就是這樣'])
  })

  it('做錯：只講最重要的一條（照規則順序），講錯在哪＋怎麼改（cues.ts 的 live 句，ROY-796）、不寫數字', () => {
    const s = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' }).next(fast(0.6), 1)
    expect(s).toMatchObject({ kind: 'fix', tone: 'fix', rule: 'slow_lower', text: '放下太快了，慢慢放、控制住' })
    // 同時錯兩條：講規則順序在前面的那條（舉到頂排在慢慢放前面）
    const two = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' }).next(curl({ reach_top: ['fix', 72.4], slow_lower: ['fix', 0.5] }), 1)
    expect(two).toMatchObject({ kind: 'fix', rule: 'reach_top', text: '沒彎到頂，再往上彎到底' })
    expect(createRepCoach({ exercise: 'bicep_curl', lang: 'en' }).next(fast(0.6), 1).text).toBe('You dropped it too fast. Lower it slowly')
  })

  it('每一下做錯都講（ROY-796：第一次做錯也講錯在哪），不用等連錯 2 下', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const says = [
      coach.next(curl({ upper_arm_still: ['fix', 40] }), 1),
      coach.next(curl(), 2),
      coach.next(curl({ body_still: ['fix', 14] }), 3),
    ]
    expect(says.map((s) => [s.kind, s.text])).toEqual([
      ['fix', '手肘往前跑了，夾緊身體再舉'],
      ['praise', '漂亮'],
      ['fix', '身體在晃，站穩只動手肘'],
    ])
  })

  it('對照表查不到：退回規則的中文名，不露出代號', () => {
    // cues.ts 的高腳杯深蹲沒有 slow_lower（深蹲用 slow_descent）
    expect(fixLine('goblet_squat', 'slow_lower', 'zh')).toBe('慢慢放')
    expect(fixLine('goblet_squat', 'slow_lower', 'zh')).not.toContain('slow_lower')
  })

  it('每條都看不到：這下看不清楚', () => {
    expect(createRepCoach({ exercise: 'bicep_curl', lang: 'zh' }).next(unseen(), 1)).toMatchObject({ kind: 'unseen', tone: 'unseen', text: '這下看不清楚' })
  })

  it('同一條規則連續錯 2 下：第 2 下換成長句，教練口吻、不寫數字', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    expect(coach.next(fast(0.6), 1).kind).toBe('fix')
    const long = coach.next(fast(0.5), 2)
    expect(long).toMatchObject({ kind: 'long', rule: 'slow_lower', tone: 'fix' })
    expect(long.text).toBe('放下時慢一點，控制住。你連兩下都放得有點快，下一下數兩拍再放。')
    expect(long.text).toMatch(NO_DIGITS)
  })

  it('中間隔了一下做對：不算連續，不講長句', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    expect([fast(0.6), curl(), fast(0.5)].map((r, i) => coach.next(r, i + 1).kind)).toEqual(['fix', 'praise', 'fix'])
  })

  it('同一條規則講過長句就不再講：之後連續錯照樣只給短句', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const kinds = [0.6, 0.5, 0.5, 0.4, 0.6].map((s, i) => coach.next(fast(s), i + 1).kind)
    expect(kinds).toEqual(['fix', 'long', 'fix', 'fix', 'fix'])
  })

  it('一組最多 3 句長句：第 4 條連續錯的規則只給短句；reset 之後重新算', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const pairs: CheckId[] = ['reach_top', 'reach_bottom', 'upper_arm_still', 'body_still']
    const value: Record<string, number> = { reach_top: 70, reach_bottom: 140, upper_arm_still: 40, body_still: 15 }
    const says = pairs.flatMap((id, k) => [1, 2].map((j) => coach.next(curl({ [id]: ['fix', value[id]] }), k * 2 + j)))
    expect(says.filter((s) => s.kind === 'long').map((s) => s.rule)).toEqual(['reach_top', 'reach_bottom', 'upper_arm_still'])
    expect(says.filter((s) => s.kind === 'long')).toHaveLength(MAX_LONG_PER_SET)
    expect(says.at(-1)).toMatchObject({ kind: 'fix', rule: 'body_still', text: '身體在晃，站穩只動手肘' })
    for (const s of says) expect(s.text).toMatch(NO_DIGITS)
    coach.reset()
    coach.next(curl({ body_still: ['fix', 15] }), 1)
    expect(coach.next(curl({ body_still: ['fix', 16] }), 2)).toMatchObject({ kind: 'long', rule: 'body_still' })
  })

  it('長句可以換成別的函式（之後換 LLM）：拿到規則和連續錯的那幾下', () => {
    const seen: Parameters<LongAdvice>[0][] = []
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'en', longAdvice: (x) => (seen.push(x), `LLM:${x.check}`) })
    coach.next(fast(0.6), 3)
    expect(coach.next(fast(0.5), 4).text).toBe('LLM:slow_lower')
    expect(seen[0].reps.map((r) => [r.n, r.check.value])).toEqual([
      [3, 0.6],
      [4, 0.5],
    ])
    expect(templateLongAdvice(seen[0])).toBe('Lower it slowly. The last two reps both came down a bit fast. Count two on the way down next time.')
  })

  it('每條即時規則都有長句的字（不會露出 {miss}、{next}）', () => {
    for (const [exercise, cfg] of Object.entries(EXERCISES))
      for (const spec of cfg.checks)
        for (const lang of ['zh', 'en'] as const) {
          const text = templateLongAdvice({ exercise: exercise as keyof typeof EXERCISES, check: spec.id, reps: [], lang })
          expect(text, `${exercise}/${spec.id}/${lang}`).not.toMatch(/[{}]|undefined/)
          expect(text).toMatch(NO_DIGITS)
        }
  })

  it('稱讚詞照連續做對的下數變強（Good → Nice → Great → Perfect）；做錯歸零，看不清楚不算也不歸零', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const seq = [curl(), curl(), curl(), unseen(), curl(), curl(), fast(0.5), curl()]
    expect(seq.map((r, i) => coach.next(r, i + 1)).map((s) => s.praise ?? s.kind)).toEqual(['Good', 'Good', 'Nice', 'unseen', 'Nice', 'Great', 'fix', 'Good'])
  })

  it('範例片（Kimmerle 側面彎舉）的骨架：10 下都做對，稱讚一路從 Good 升到 Perfect', () => {
    const fx = JSON.parse(readFileSync(new URL('../live/fixtures/bicep_curl_side_kimmerle.json', import.meta.url), 'utf8'))
    const reps = analyze('bicep_curl', fx.frames, fx.w, fx.h, { final: true }).reps
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const says = reps.map((r, i) => coach.next(r, i + 1))
    expect(says.map((s) => s.kind)).toEqual(Array(10).fill('praise'))
    expect(says.map((s) => s.praise)).toEqual(['Good', 'Good', 'Nice', 'Nice', 'Great', 'Great', 'Great', 'Perfect', 'Perfect', 'Perfect'])
  })
})

/**
 * ROY-796 第 2 個 PR（C）：做對的那一下，整組有趨勢（越做越快、開始借力、幅度越來越小）時講趨勢句（固定模板），
 * 每種趨勢一組講一次；做錯照舊講錯在哪＋怎麼改（優先）。參考 Profile：新手用溫和的版本，有傷病第一次提醒時加「不舒服就停」。
 */
describe('整組趨勢與 Profile（ROY-796 C）', () => {
  const lower = (sec: number) => curl({ slow_lower: ['ok', sec] })

  it('下放越來越快（三下都還過門檻）：第 3 下講趨勢句（新手版本），同一種趨勢這組不再講；做錯照樣優先講錯在哪', () => {
    const coach = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const says = [lower(1.5), lower(1.2), lower(0.95), lower(0.85)].map((r, i) => coach.next(r, i + 1))
    expect(says.map((s) => s.kind)).toEqual(['praise', 'praise', 'trend', 'praise'])
    expect(says[2]).toMatchObject({ tone: 'ok', trend: 'faster', text: '最近放得有點快，下一下慢慢放就好', voice: 'trend.faster.gentle', praise: 'Nice' })
    expect(says[2].text).toMatch(NO_DIGITS)
    const fixFirst = createRepCoach({ exercise: 'bicep_curl', lang: 'zh' })
    const s = [lower(1.5), lower(1.2), fast(0.6)].map((r, i) => fixFirst.next(r, i + 1))
    expect(s[2]).toMatchObject({ kind: 'fix', rule: 'slow_lower' })
  })

  it('中階以上用直接的版本；有傷病：這組第一次糾正或講趨勢時加「不舒服就停」，之後不再加；reset 後重新算', () => {
    const firm = createRepCoach({ exercise: 'bicep_curl', lang: 'zh', profile: () => ({ level: 'advanced', injured: false }) })
    expect([lower(1.5), lower(1.2), lower(0.95)].map((r, i) => firm.next(r, i + 1)).at(-1)?.text).toBe('最近三下放得越來越快，下一下數兩拍再放')
    const hurt = createRepCoach({ exercise: 'bicep_curl', lang: 'zh', profile: () => ({ level: 'beginner', injured: true }) })
    expect(hurt.next(curl(), 1).text, '做對的短句不加').toBe('漂亮')
    expect(hurt.next(fast(0.6), 2).text).toBe('放下太快了，慢慢放、控制住。不舒服就停')
    expect(hurt.next(curl({ body_still: ['fix', 14] }), 3).text).toBe('身體在晃，站穩只動手肘')
    hurt.reset()
    expect(hurt.next(fast(0.6), 1).text).toBe('放下太快了，慢慢放、控制住。不舒服就停')
    const en = createRepCoach({ exercise: 'bicep_curl', lang: 'en', profile: () => ({ level: 'beginner', injured: true }) })
    expect(en.next(fast(0.6), 1).text).toBe('You dropped it too fast. Lower it slowly. Stop if it hurts')
  })
})

describe('整組總結的語音（ROY-796 C）：不寫數字的版本，照要改最多下的那條規則', () => {
  const report = ReportSchema.parse(structuredClone(allVerified))
  it('有要改的：<動作>.set.<規則>；都過關：set.ok；沒有計入：不念', () => {
    expect(setSummaryVoice(report, 'bicep_curl')).toBe('bicep_curl.set.trunk_swing')
    const clean = { ...report, reps: report.reps.map((r) => ({ ...r, checks: r.checks.map((c) => ({ ...c, outcome: 'ok' as const })) })) }
    expect(setSummaryVoice(clean, 'bicep_curl')).toBe('set.ok')
    const none = structuredClone(report)
    none.sections.overview.reps_counted = 0
    expect(setSummaryVoice(none, 'bicep_curl')).toBeNull()
  })
})

describe('tempoOf：小卡速度條（下放秒數對門檻，不顯示數字）', () => {
  it('比門檻快＝fast；比例＝秒數÷門檻；量不到是 null', () => {
    expect(tempoOf(fast(0.4))).toEqual({ ratio: 0.5, fast: true })
    expect(tempoOf(curl())).toEqual({ ratio: 1.5 / 0.8, fast: false })
    expect(tempoOf(curl({ slow_lower: ['unknown', null] }))).toBeNull()
  })
})

describe('setSummary：查核後只講一句', () => {
  const report = ReportSchema.parse(structuredClone(allVerified))
  it('講要改最多下的那條規則，寫計入幾下裡有幾下', () => {
    expect(setSummary(report, 'zh')).toBe('計入 6 下，有 3 下身體借力')
    expect(setSummary(report, 'en')).toBe('6 reps counted; Torso swing on 3 of them')
  })
  it('每一下都有：寫「N 下都有」；都沒有要改：每一下都過關；沒有計入：另一句', () => {
    const all = structuredClone(report)
    all.sections.overview.reps_counted = 3
    expect(setSummary(all, 'zh')).toBe('計入 3 下，身體借力 3 下都有')
    const clean = { ...report, reps: report.reps.map((r) => ({ ...r, checks: r.checks.map((c) => ({ ...c, outcome: 'ok' as const })) })) }
    expect(setSummary(clean, 'zh')).toBe('計入 6 下，每一下都過關')
    const none = structuredClone(report)
    none.sections.overview.reps_counted = 0
    expect(setSummary(none, 'zh')).toBe('這組沒有計入的次數')
  })
})
