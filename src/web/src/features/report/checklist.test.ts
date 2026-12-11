import { describe, expect, it } from 'vitest'
import allVerified from '../../../../../contracts/fixtures/report/all_verified.json'
import { Report as ReportSchema } from '@contracts/report'
import { reasonText } from './CheckRow'
import { checkSections, collectCheckSections, sectionsFor, type CheckSectionDef, type Sentence } from './check-sections'
import { groundingOf, sentenceIds } from './panels/advice'
import checklistStrings from './panels/checklist.strings'
import { panels } from './panels'
import type { Report } from './useAnalysisData'

const report = (): Report => ReportSchema.parse(structuredClone(allVerified))
const claim = (r: Report, id: string) => r.claims.find((c) => c.id === id)!

describe('groundingOf：每句憑什麼說', () => {
  it('有 check_ids → 連到那幾列（照句子自己的 check_ids，不照順序配）', () => {
    expect(groundingOf(claim(report(), 's2'))).toEqual({ kind: 'checks', checkIds: ['r4:trunk_swing', 'r5:trunk_swing', 'r6:trunk_swing'] })
    expect(groundingOf(claim(report(), 's3'))).toEqual({ kind: 'checks', checkIds: ['r5:eccentric_fast'] })
  })
  it('範例檔裡沒有 check_ids 的三句（概況、做得好的、下一組）列它們自己的根據，不算缺根據', () => {
    const r = report()
    expect(groundingOf(claim(r, 's1'))).toMatchObject({ kind: 'other', count: true, reps: [7] })
    expect(groundingOf(claim(r, 's4'))).toMatchObject({ kind: 'other', count: false, reps: [1, 2, 3, 4] })
    expect(groundingOf(claim(r, 's5'))).toMatchObject({ kind: 'other', ruleId: 'trunk_swing' })
  })
  it('要改的沒連到任何一列 → 缺根據（就算 basis 有規則也一樣）', () => {
    const s: Sentence = { ...claim(report(), 's2'), check_ids: [] }
    expect(groundingOf(s)).toEqual({ kind: 'missing' })
  })
  it('其他段什麼根據都沒有 → 缺根據', () => {
    const s: Sentence = { ...claim(report(), 's4'), evidence: [], basis: { kind: 'none', rule: null, model: null } }
    expect(groundingOf(s)).toEqual({ kind: 'missing' })
  })
})

describe('sentenceIds：四段照 sections', () => {
  it('概況、要改的、做得好的、下一組', () => {
    const r = report()
    expect(sentenceIds(r.sections, 'overview')).toEqual(['s1'])
    expect(sentenceIds(r.sections, 'to_fix')).toEqual(['s2', 's3'])
    expect(sentenceIds(r.sections, 'did_well')).toEqual(['s4'])
    expect(sentenceIds(r.sections, 'next_set')).toEqual(['s5'])
    expect(sentenceIds({ ...r.sections, did_well: null, next_set: { ...r.sections.next_set, sentence_id: null } }, 'did_well')).toEqual([])
  })
})

describe('reasonText：原因代號不留空', () => {
  const t = checklistStrings.en
  it('認得的代號給一句話；不認得的照原樣列出', () => {
    expect(reasonText(t, 'rule_model_disagree')).toMatch(/rule flagged it but the model said no/)
    expect(reasonText(t, 'brand_new_code')).toBe('Reason code: brand_new_code')
    expect(reasonText(t, null)).toBeNull()
  })
})

describe('外掛點', () => {
  it('面板：檢查清單、建議、看不到的項目排在數字面板之後', () => {
    const ids = panels.map((p) => p.id)
    const at = (id: string) => ids.indexOf(id)
    expect(at('checklist')).toBeGreaterThan(at('rep_numbers'))
    expect(at('advice')).toBeGreaterThan(at('checklist'))
    expect(at('not_visible')).toBeGreaterThan(at('advice'))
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
  it('展開區的內容由 D8b2（ROY-626）加檔：檢查掛出處、模型機率、證據幀；句子掛改寫前的原句', () => {
    expect(checkSections.filter((s) => s.target === 'check').map((s) => s.id)).toEqual(['rule_basis', 'model_basis', 'evidence_frames'])
    expect(checkSections.filter((s) => s.target === 'sentence').map((s) => s.id)).toEqual(['original_text'])
  })
})
