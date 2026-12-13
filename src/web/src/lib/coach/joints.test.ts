import { describe, expect, it } from 'vitest'
import { cueFor, CUES } from './cues'
import { FOCUS, focusFor, sided } from './joints'

type Rules = { exercise?: string; form_checks?: { id: string; required_joints?: string[] }[] }
const rules = import.meta.glob<Rules>('../../../../../src/groundedcoach/exercises/*/rules.json', { eager: true, import: 'default' })
const exerciseOf = (path: string) => /exercises\/([^/]+)\/rules\.json$/.exec(path)![1]!

describe('總結頁的關鍵幀要圈哪裡（joints.ts）', () => {
  it('至少掃到 5 個動作的規則檔', () => {
    expect(Object.keys(rules).length).toBeGreaterThanOrEqual(5)
  })

  it.each(Object.keys(rules))('%s：每條規則都有對照，圈的關節都在 required_joints 裡', (path) => {
    const ex = exerciseOf(path)
    for (const check of rules[path]!.form_checks ?? []) {
      const f = focusFor(ex, check.id)
      expect(f, `${ex}/${check.id}`).not.toBeNull()
      expect(check.required_joints, `${ex}/${check.id}`).toEqual(expect.arrayContaining(f!.joints))
    }
  })

  it.each(Object.keys(rules).filter((p) => exerciseOf(p) in CUES))('%s：每條規則都有教練話（cues.ts）', (path) => {
    const ex = exerciseOf(path)
    for (const check of rules[path]!.form_checks ?? []) expect(cueFor(ex, check.id), `${ex}/${check.id}`).not.toBeNull()
  })

  it('對照表只放規則檔裡有的規則（打錯字會在這裡抓到）', () => {
    const known = new Map(Object.entries(rules).map(([p, r]) => [exerciseOf(p), new Set((r.form_checks ?? []).map((c) => c.id))]))
    for (const [ex, table] of Object.entries(FOCUS)) for (const id of Object.keys(table)) expect(known.get(ex)?.has(id), `${ex}/${id}`).toBe(true)
  })

  it('不分左右的名稱展開成骨架點名稱；對不到時是 null', () => {
    expect(sided('elbow')).toEqual(['left_elbow', 'right_elbow'])
    expect(sided('nose')).toEqual(['nose'])
    expect(focusFor('bicep_curl', 'nope')).toBeNull()
    expect(focusFor('nope', 'trunk_swing')).toBeNull()
  })
})
