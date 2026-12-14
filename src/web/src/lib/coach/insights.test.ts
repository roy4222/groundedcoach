import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { analyze } from '@/lib/live/engine'
import { EXERCISES } from '@/lib/live/exercises'
import type { CheckResult, ExerciseId, PoseFrame, Rep } from '@/lib/live/types'
import { coachProfile, DEFAULT_PROFILE, repStats, romTarget, trendLine, trendOf, trendVoice, type RepStats, type TrendKind } from './insights'

/**
 * ROY-796 第 2 個 PR（C）：每一下的速度、幅度、左右，和整組的趨勢（越做越快、開始借力、幅度越來越小、左右不平均）。
 * 數據都是瀏覽器量的；句子是固定的模板（不讓 AI 現寫），泡泡裡不寫秒數和角度。
 */
const NO_DIGITS = /^[^0-9０-９°]+$/

/** 一下：給下放秒數、上臂晃動、幅度（最小、最大），其他都過。 */
function curl(lower: number, swing = 10, rom: [number, number] = [45, 175]): Rep {
  const value: Record<string, number> = { min_angle: rom[0], max_angle: rom[1], upper_arm_swing: swing, trunk_sway: 3, eccentric_sec: lower }
  const checks = EXERCISES.bicep_curl.checks.map((spec): CheckResult => ({ ...spec, value: value[spec.metric], outcome: 'ok' }))
  return { start: 0, top: 1, end: 1 + lower, checks, score: 100, rom: { min: rom[0], max: rom[1] } }
}
const stats = (reps: Rep[], ex: ExerciseId = 'bicep_curl') => reps.map((r) => repStats(ex, r))

describe('每一下的數據（repStats）', () => {
  it('下放秒數、借力的量（上臂晃動、身體晃動）、幅度、左右', () => {
    expect(repStats('bicep_curl', curl(1.2, 14))).toEqual({ lower: 1.2, swing: { upper_arm_still: 14, body_still: 3 }, range: 130, uneven: null })
    const press: Rep = { start: 0, top: 1, end: 2, checks: [], score: 100, rom: { min: 90, max: 170 }, sym: { diff: 20 } }
    expect(repStats('shoulder_press', press)).toMatchObject({ lower: 1, range: 80, uneven: true })
  })
})

describe('整組趨勢（trendOf，看最近 3 下）', () => {
  const cases: [string, Rep[], TrendKind | null][] = [
    ['下放 1.5 → 1.2 → 0.95 秒：越做越快', [curl(1.5), curl(1.2), curl(0.95)], 'faster'],
    ['只差一點點（Kimmerle 第 2–4 下 1.83 → 1.75 → 1.5）：不算', [curl(1.83), curl(1.75), curl(1.5)], null],
    ['還很慢（2.6 → 2.3 → 2.0，都超過門檻兩倍）：不算', [curl(2.6), curl(2.3), curl(2.0)], null],
    ['上臂晃動 10 → 18 → 26°（門檻 35）：開始借力', [curl(1.5, 10), curl(1.5, 18), curl(1.5, 26)], 'swing'],
    ['Kimmerle 前 3 下的上臂晃動 8.6 → 14.3 → 17.8°：還離門檻很遠，不算', [curl(1.5, 8.6), curl(1.5, 14.3), curl(1.5, 17.8)], null],
    ['幅度 130 → 122 → 112°：越來越小', [curl(1.5, 10, [45, 175]), curl(1.5, 10, [50, 172]), curl(1.5, 10, [58, 170])], 'shrink'],
    ['只有 2 下：還看不出趨勢', [curl(1.5), curl(1.0)], null],
  ]
  it.each(cases)('%s', (_name, reps, want) => expect(trendOf('bicep_curl', stats(reps))).toBe(want))

  it('左右不平均：雙手一起做的動作最近 2 下都差 15° 以上；量不到（null）不講', () => {
    const press = (diff: number | null): RepStats => ({ lower: 1.5, swing: {}, range: 80, uneven: diff === null ? null : diff >= 15 })
    expect(trendOf('shoulder_press', [press(5), press(20), press(25)])).toBe('uneven')
    expect(trendOf('shoulder_press', [press(20), press(5), press(25)])).toBeNull()
    expect(trendOf('shoulder_press', [press(null), press(null), press(null)])).toBeNull()
  })

  it('Kimmerle 整支 10 下（範例片）：每一個前綴都沒有趨勢（不亂講）', () => {
    const clip = JSON.parse(readFileSync(new URL('../live/fixtures/bicep_curl_side_kimmerle.json', import.meta.url), 'utf8')) as { w: number; h: number; frames: PoseFrame[] }
    const reps = analyze('bicep_curl', clip.frames, clip.w, clip.h).reps
    expect(reps).toHaveLength(10)
    const s = stats(reps)
    for (let i = 1; i <= s.length; i++) expect(trendOf('bicep_curl', s.slice(0, i)), `前 ${i} 下`).toBeNull()
  })
})

describe('趨勢的句子（模板，參考 Profile）', () => {
  const kinds: TrendKind[] = ['faster', 'swing', 'shrink', 'uneven']
  it('中英都有、沒有數字；新手（沒填背景也算）用溫和的版本，中階以上用直接的版本', () => {
    for (const kind of kinds)
      for (const lang of ['zh', 'en'] as const) {
        const soft = trendLine('bicep_curl', kind, DEFAULT_PROFILE, lang)
        const firm = trendLine('bicep_curl', kind, { level: 'advanced', injured: false }, lang)
        expect(soft, `${kind}/${lang}`).toMatch(NO_DIGITS)
        expect(firm, `${kind}/${lang}`).toMatch(NO_DIGITS)
        expect(soft).not.toBe(firm)
      }
    expect(trendLine('bicep_curl', 'faster', { level: 'intermediate', injured: false }, 'zh')).toBe('最近三下放得越來越快，下一下數兩拍再放')
    expect(trendLine('goblet_squat', 'faster', { level: 'intermediate', injured: false }, 'zh')).toBe('最近三下蹲得越來越快，下一下數兩拍再蹲')
  })

  it('語音的名字照句子決定（同一句不同動作共用一個檔）', () => {
    expect(trendVoice('bicep_curl', 'faster', DEFAULT_PROFILE)).toBe('trend.faster.gentle')
    expect(trendVoice('shoulder_press', 'faster', { level: 'advanced', injured: false })).toBe('trend.faster.firm')
    expect(trendVoice('goblet_squat', 'faster', DEFAULT_PROFILE)).toBe('trend.faster_squat.gentle')
  })

  it('Profile：讀不到、沒填當新手、無傷病；有任何傷病記成 injured', () => {
    expect(coachProfile(null)).toEqual(DEFAULT_PROFILE)
    expect(DEFAULT_PROFILE).toEqual({ level: 'beginner', injured: false })
    expect(coachProfile({ level: 'intermediate', injuries: [{ area: 'shoulder', note: null }] })).toEqual({ level: 'intermediate', injured: true })
  })
})

describe('幅度的目標（Details 用；照動作設定裡主角度最小、最大的檢查）', () => {
  const pick = (specs: readonly { op: string; limit: number }[]) => specs.map(({ op, limit }) => ({ op, limit }))
  it.each([
    ['bicep_curl', { min: [{ op: '<', limit: 60 }], max: [{ op: '>', limit: 150 }] }],
    ['shoulder_press', { min: [{ op: '<', limit: 100 }], max: [{ op: '>', limit: 125 }] }],
    ['lateral_raise', { min: [], max: [{ op: '>', limit: 75 }, { op: '<', limit: 110 }] }],
    ['goblet_squat', { min: [{ op: '<', limit: 100 }], max: [] }],
  ] as const)('%s', (ex, want) => {
    const t = romTarget(ex)
    expect({ min: pick(t.min), max: pick(t.max) }).toEqual(want)
  })
})
