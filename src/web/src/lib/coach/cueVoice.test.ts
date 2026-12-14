import { describe, expect, it } from 'vitest'
import { EXERCISES } from '@/lib/live/exercises'
import type { ExerciseId } from '@/lib/live/types'
import { isMidCheck } from '@/lib/live/engine'
import { estimateSec, plan, usd } from '../../../scripts/gen-cue-voice.ts'
import { CUES, MID, WHY } from './cues'
import { cueVoiceUrl, extraCueClips, liveCueClips, liveCueUrls } from './cueVoice'

/** 句子裡不能有數字（秒數、角度都不寫，12/13 Boss 定案） */
const NO_DIGITS = /^[^0-9０-９°]+$/
const ids = Object.keys(EXERCISES) as ExerciseId[]

describe('cues.ts 的即時建議句（ROY-796：做錯那一下講「錯在哪＋怎麼改」）', () => {
  it.each(ids)('%s：每條前端規則都有中英的建議句，沒有數字，和「怎麼誇」不一樣', (ex) => {
    for (const { id } of EXERCISES[ex].checks) {
      const cue = CUES[ex]?.[id]
      expect(cue, `${ex}/${id}`).toBeDefined()
      for (const lang of ['zh', 'en'] as const) {
        expect(cue!.live[lang], `${ex}/${id}/${lang}`).toMatch(NO_DIGITS)
        expect(cue!.live[lang]).not.toBe(cue!.good[lang])
      }
      // 「錯在哪＋怎麼改」：中文兩段（逗號隔開），英文兩句
      expect(cue!.live.zh.split('，').length, `${ex}/${id}：${cue!.live.zh}`).toBeGreaterThanOrEqual(2)
      expect(cue!.live.en.split('. ').length, `${ex}/${id}：${cue!.live.en}`).toBeGreaterThanOrEqual(2)
    }
  })

  it('總結頁用的後端規則也有建議句（同一份表，型別要求每條都有）', () => {
    for (const table of Object.values(CUES)) for (const cue of Object.values(table)) for (const lang of ['zh', 'en'] as const) expect(cue.live[lang]).toMatch(NO_DIGITS)
  })
})

describe('建議句的語音檔', () => {
  it('每個動作的每條前端規則 × 中英各一個檔，檔名由動作、規則、語言決定', () => {
    const clips = liveCueClips()
    const expected = ids.reduce((n, ex) => n + EXERCISES[ex].checks.length, 0) * 2
    expect(clips).toHaveLength(expected)
    expect(new Set(clips.map((c) => c.name)).size).toBe(expected)
    expect(clips.find((c) => c.name === 'zh/bicep_curl.slow_lower')).toMatchObject({ exercise: 'bicep_curl', rule: 'slow_lower', lang: 'zh', text: CUES.bicep_curl.slow_lower.live.zh })
    expect(cueVoiceUrl('bicep_curl', 'slow_lower', 'en')).toBe('/audio/cue/en/bicep_curl.slow_lower.mp3')
    expect(liveCueUrls('goblet_squat', 'zh')).toEqual(EXERCISES.goblet_squat.checks.map((c) => `/audio/cue/zh/goblet_squat.${c.id}.mp3`))
  })

  it('生成腳本：一樣的句子只錄一次（複製成各自的檔名），已經有檔的跳過，估計花費在 0.5 美元以內', () => {
    const clips = liveCueClips()
    const all = plan(clips, () => false, false)
    expect(all.reduce((n, p) => n + p.files.length, 0)).toBe(clips.length)
    expect(all.length).toBe(new Set(clips.map((c) => `${c.lang}\n${c.text}`)).size)
    expect(all.length).toBeLessThan(clips.length) // 「慢慢放」幾個動作共用
    const slow = all.find((p) => p.files.includes('zh/bicep_curl.slow_lower.mp3'))!
    expect(slow.files).toEqual(expect.arrayContaining(['zh/shoulder_press.slow_lower.mp3', 'zh/lateral_raise.slow_lower.mp3', 'zh/bent_over_row.slow_lower.mp3']))
    expect(usd(all.reduce((s, p) => s + p.estSec, 0))).toBeLessThan(0.5)
    // 已經有檔的跳過；--force 全部重錄
    expect(plan(clips, () => true, false)).toEqual([])
    expect(plan(clips, () => true, true)).toHaveLength(all.length)
    expect(plan(clips, (f) => f !== 'en/goblet_squat.depth.mp3', false).map((p) => p.files)).toEqual([['en/goblet_squat.depth.mp3']])
  })

  it('估計秒數：中文照字數、英文照字元，標點不算', () => {
    expect(estimateSec('放下太快了，慢慢放', 'zh')).toBeCloseTo(8 / 4 + 0.4)
    expect(estimateSec('a'.repeat(28), 'en')).toBeCloseTo(2 + 0.4)
  })
})

/**
 * ROY-796 第 2 個 PR：做到一半的提醒（mid，只顯示、不出聲）、為什麼（why，細節裡顯示、不念），
 * 語音第 2 批（C）：趨勢句（泡泡講、要念）、整組總結（不寫數字的版本，要念）。
 */
describe('做到一半的提醒、為什麼、語音第 2 批（ROY-796）', () => {
  it.each(ids)('%s：做到一半看得出來的規則都有 mid 句；每條前端規則都有 why 句（中英、沒有數字）', (ex) => {
    for (const spec of EXERCISES[ex].checks) {
      for (const lang of ['zh', 'en'] as const) {
        expect(WHY[ex]?.[spec.id]?.[lang], `why ${ex}/${spec.id}/${lang}`).toMatch(NO_DIGITS)
        if (isMidCheck(spec)) {
          const mid = MID[ex]?.[spec.id]?.[lang]
          expect(mid, `mid ${ex}/${spec.id}/${lang}`).toMatch(NO_DIGITS)
          expect(mid!.length, '提醒比做錯那句短').toBeLessThan(CUES[ex][spec.id].live[lang].length)
        }
      }
    }
  })

  it('第 2 批的檔：趨勢句（每種 × 溫和／直接 × 中英，深蹲的「越做越快」另一句）、整組總結（每個動作的後端規則＋都過關）', () => {
    const clips = extraCueClips()
    const names = clips.map((c) => c.name)
    expect(new Set(names).size, '名字不重複').toBe(names.length)
    expect(names).toEqual(expect.arrayContaining(['zh/trend.faster.gentle', 'en/trend.faster.firm', 'zh/trend.faster_squat.firm', 'en/trend.swing.gentle', 'zh/trend.shrink.firm', 'en/trend.uneven.gentle']))
    expect(names).toEqual(expect.arrayContaining(['zh/set.ok', 'en/set.ok', 'zh/bicep_curl.set.trunk_swing', 'en/goblet_squat.set.trunk_lean']))
    expect(names, '前端規則的檔在第 1 批').not.toContain('zh/bicep_curl.set.slow_lower')
    for (const c of clips) expect(c.text, c.name).toMatch(NO_DIGITS)
    expect(clips.find((c) => c.name === 'zh/bicep_curl.set.trunk_swing')!.text).toContain(CUES.bicep_curl.trunk_swing.fix.zh)
    // 和第 1 批不重名
    const first = new Set(liveCueClips().map((c) => c.name))
    expect(names.filter((n) => first.has(n))).toEqual([])
  })

  it('第 2 批估計花費在 0.40 美元以內（Boss 總上限 1 美元，第 1 批用了約 0.065）', () => {
    const todo = plan(extraCueClips(), () => false, false)
    expect(usd(todo.reduce((s, p) => s + p.estSec, 0))).toBeLessThan(0.4)
  })
})
