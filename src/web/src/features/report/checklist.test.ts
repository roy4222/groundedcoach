import { describe, expect, it } from 'vitest'
import allVerified from '../../../../../contracts/fixtures/report/all_verified.json'
import { Report as ReportSchema } from '@contracts/report'
import { orTriggerOf, reasonText } from './CheckRow'
import { checkSections, collectCheckSections, sectionsFor, type CheckSectionDef } from './check-sections'
import checklistStrings from './panels/checklist.strings'
import { panels } from './panels'
import type { Report } from './useAnalysisData'

const report = (): Report => ReportSchema.parse(structuredClone(allVerified))
const claim = (r: Report, id: string) => r.claims.find((c) => c.id === id)!

describe('reasonText：原因代號不留空', () => {
  const t = checklistStrings.en
  it('認得的代號給一句話；不認得的照原樣列出', () => {
    expect(reasonText(t, 'rule_model_disagree')).toMatch(/rule flagged it but the model said no/)
    expect(reasonText(t, 'brand_new_code')).toBe('Reason code: brand_new_code')
    expect(reasonText(t, null)).toBeNull()
  })
  it('中文：字串檔沒有的代號退回中文對照表（查核原因、沒量到的原因），不露出代號', () => {
    const zh = checklistStrings.zh
    expect(reasonText(zh, 'count_contradicted', 'zh')).toBe('句子說的次數和實際計次不同')
    expect(reasonText(zh, 'too_few_reps', 'zh')).toBe('次數太少')
    expect(reasonText(zh, 'brand_new_code', 'zh')).toBe('原因代號：brand_new_code')
  })
})

describe('orTriggerOf：被「或」條件觸發的列', () => {
  it('範例檔 r6:trunk_swing 的值沒過門檻、但被 shoulder_shift_norm 觸發 → 回那個特徵；主條件觸發或沒觸發 → null', () => {
    const checks = report().reps.flatMap((r) => r.checks)
    const row = (id: string) => checks.find((c) => c.check_id === id)!
    expect(row('r6:trunk_swing').rule.value).toBeLessThan(row('r6:trunk_swing').rule.threshold)
    expect(orTriggerOf(row('r6:trunk_swing'))).toBe('shoulder_shift_norm')
    expect(orTriggerOf(row('r4:trunk_swing'))).toBeNull()
    expect(checks.filter((c) => c.rule.triggered_by === null).map(orTriggerOf)).toEqual(checks.filter((c) => c.rule.triggered_by === null).map(() => null))
  })
})

describe('外掛點', () => {
  it('面板：AI 教練排在分數標頭後面、每一下前面；檢查清單、看不到的項目收在細節，排在數字之後', () => {
    const ids = panels.map((p) => p.id)
    const at = (id: string) => ids.indexOf(id)
    expect(at('coach')).toBe(at('header') + 1)
    expect(at('rep_chips')).toBe(at('coach') + 1)
    expect(at('checklist')).toBeGreaterThan(at('rep_numbers'))
    expect(at('not_visible')).toBeGreaterThan(at('checklist'))
    const zone = (id: string) => panels.find((p) => p.id === id)?.zone ?? 'main'
    expect(['rep_numbers', 'frame_values', 'checklist', 'not_visible', 'models'].map(zone)).toEqual(Array(5).fill('details'))
  })
  it('展開區：照 order 排、id 重複或格式不對會丟錯；target 分開', () => {
    const C = () => null
    const a: CheckSectionDef = { id: 'a', order: 2, target: 'check', Component: C }
    const b: CheckSectionDef = { id: 'b', order: 1, target: 'sentence', Component: C }
    expect(collectCheckSections({ './a.tsx': a, './b.tsx': b }).map((s) => s.id)).toEqual(['b', 'a'])
    expect(() => collectCheckSections({ './a.tsx': a, './a2.tsx': { ...a } })).toThrow(/重複/)
    expect(() => collectCheckSections({ './x.tsx': { ...a, target: 'row' as never } })).toThrow(/target/)
    const r = report()
    const all = [a, b]
    expect(sectionsFor({ target: 'check', check: r.reps[0]!.checks[0]!, report: r }, all).map((s) => s.id)).toEqual(['a'])
    expect(sectionsFor({ target: 'sentence', sentence: claim(r, 's1'), report: r }, all).map((s) => s.id)).toEqual(['b'])
  })
  it('本票不放展開區的內容（D8b2 加檔）', () => {
    expect(checkSections).toEqual([])
  })
})
