import { readdirSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { parseMotion } from '@/preview/motion-format'
import { ruleName } from './rule-name'

// 3D 示範頁「常見錯誤」一行的規則名稱（PM 第 2 輪驗收第 3 項：畫面上曾經是「規則 upper_arm_swing」）。
// 規則代號從動作檔的 errors[].rule_id 和每個動作資料夾規則檔的 form_checks[].id 讀，不手抄。
type Obj = Record<string, unknown>
// 動作資料夾（`__pycache__` 這類底線開頭的不算）：加動作不用改這裡的數字
const exerciseDirs = readdirSync(new URL('../../../../../src/groundedcoach/exercises/', import.meta.url), { withFileTypes: true })
  .filter((d) => d.isDirectory() && !d.name.startsWith('_') && !d.name.startsWith('.'))
  .map((d) => d.name)
const motions = Object.entries(import.meta.glob<string>('@motions/*.json', { eager: true, query: '?raw', import: 'default' }))
  .filter(([path]) => !path.endsWith('/motion.schema.json'))
  .map(([, src]) => parseMotion(src))
const rules = Object.values(
  import.meta.glob('../../../../../src/groundedcoach/exercises/*/rules.json', { eager: true, import: 'default' }),
) as Obj[]
const ruleIds = [...new Set(rules.flatMap((r) => (r.form_checks as Obj[]).map((c) => String(c.id))))]
const errors = motions.flatMap((m) => m.errors)

const SNAKE = /\b[a-z][a-z0-9]*_[a-z0-9_]+\b/

describe('3D 示範頁的規則名稱', () => {
  it('真的讀到動作檔的錯誤版與每個動作資料夾的規則檔', () => {
    expect(exerciseDirs.length).toBeGreaterThanOrEqual(6)
    expect(rules).toHaveLength(exerciseDirs.length)
    expect(errors.length).toBeGreaterThan(0)
    expect(ruleIds.length).toBeGreaterThanOrEqual(19)
  })

  it('動作檔每個錯誤版：中文照規則對照表、英文同報告檢查列，都不是代號', () => {
    for (const e of errors) {
      expect(ruleName(e.rule_id, 'zh', e.name.zh), e.rule_id).not.toMatch(/[A-Za-z]/)
      expect(ruleName(e.rule_id, 'en', e.name.en), e.rule_id).not.toMatch(SNAKE)
    }
    expect(ruleName('upper_arm_swing', 'zh', '上臂晃動')).toBe('上臂晃動')
    expect(ruleName('upper_arm_swing', 'en', 'Upper arms swing')).toBe('Upper arm swing')
  })

  it('規則檔的每條規則（以後加錯誤版時用得到）：中文沒有英文字母，英文沒有 snake_case', () => {
    for (const id of ruleIds) {
      expect(ruleName(id, 'zh', '（錯誤版名稱）'), id).not.toMatch(/[A-Za-z]/)
      expect(ruleName(id, 'en', '(mistake name)'), id).not.toMatch(SNAKE)
    }
  })

  it('中文對照表沒有的規則：用錯誤版自己的名稱，不露代號', () => {
    expect(ruleName('made_up_rule', 'zh', '亂編的錯誤')).toBe('亂編的錯誤')
    expect(ruleName('made_up_rule', 'en', 'Made up')).toBe('Made up rule')
  })
})
