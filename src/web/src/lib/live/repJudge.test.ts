import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { LiveRepMeta, LiveRepResult } from '@contracts/live_rep'
import resultJev from '../../../../../contracts/fixtures/live_rep/result_jev.json'
import resultTimeout from '../../../../../contracts/fixtures/live_rep/result_model_timeout.json'
import { EXERCISES } from './exercises'
import { applyModel, BACKEND_RULE, hasBackendRules, keyframeTimes, modelRep, repRules } from './repJudge'
import type { CheckId, CheckResult, ExerciseId, Outcome, Rep } from './types'

/** 後端的規則檔（src/groundedcoach/exercises/<動作>/rules.json）。 */
const backendRules = (exercise: string) =>
  (JSON.parse(readFileSync(new URL(`../../../../groundedcoach/exercises/${exercise}/rules.json`, import.meta.url), 'utf8')) as {
    form_checks: { id: string; op: string; value: number }[]
  }).form_checks

/** 一下：照動作設定的檢查，outcome 和值可以換。 */
function rep(exercise: ExerciseId, outcomes: Partial<Record<CheckId, Outcome>> = {}, values: Partial<Record<CheckId, number | null>> = {}): Rep {
  const checks: CheckResult[] = EXERCISES[exercise].checks.map((c) => ({ ...c, value: c.id in values ? values[c.id]! : c.limit, outcome: outcomes[c.id] ?? 'ok' }))
  return { start: 1, top: 2, end: 3.5, checks, score: 100 }
}

describe('瀏覽器規則 → 後端規則 id（DESIGN §3.2）', () => {
  it('彎舉照 DESIGN：upper_arm_still → upper_arm_swing、body_still → trunk_swing、slow_lower → eccentric_fast', () => {
    expect(BACKEND_RULE.bicep_curl).toEqual({ upper_arm_still: 'upper_arm_swing', body_still: 'trunk_swing', slow_lower: 'eccentric_fast' })
  })

  it('肩推不送（量法和後端不同，12/14 PM 代 Boss 決定只看規則）：沒有對應、hasBackendRules 是 false、repRules 是空的', () => {
    expect(BACKEND_RULE.shoulder_press).toEqual({})
    expect(hasBackendRules('shoulder_press')).toBe(false)
    const r = rep('shoulder_press', { lockout: 'fix', no_lean_back: 'fix' }, { lockout: 110, no_lean_back: 20 })
    expect(repRules('shoulder_press', r)).toEqual([])
  })

  it('每一條對應：瀏覽器有這項檢查、後端規則檔有這個 id，門檻一樣、比較方向相反（瀏覽器寫通過條件，後端寫要改條件）', () => {
    const flip: Record<string, string> = { '<': '>', '>': '<', '>=': '<' }
    for (const [exercise, map] of Object.entries(BACKEND_RULE) as [ExerciseId, Partial<Record<CheckId, string>>][]) {
      const back = backendRules(exercise)
      for (const [check, ruleId] of Object.entries(map)) {
        const spec = EXERCISES[exercise].checks.find((c) => c.id === check)
        const fc = back.find((r) => r.id === ruleId)
        expect(spec, `${exercise}.${check}`).toBeDefined()
        expect(fc, `${exercise} 的後端規則 ${ruleId}`).toBeDefined()
        expect(fc!.value, `${exercise}.${check} 門檻`).toBe(spec!.limit)
        expect(fc!.op, `${exercise}.${check} 比較`).toBe(flip[spec!.op])
      }
    }
  })

  it('repRules：只送有對應的；旗標＝瀏覽器說要改；看不到送 null＋false（後端記成看不到）；合 meta 的格式', () => {
    const r = rep('bicep_curl', { slow_lower: 'fix', body_still: 'unknown' }, { upper_arm_still: 12.5, slow_lower: 0.5, body_still: 4 })
    const rules = repRules('bicep_curl', r)
    expect(rules).toEqual([
      { rule_id: 'upper_arm_swing', value: 12.5, flagged: false },
      { rule_id: 'trunk_swing', value: null, flagged: false },
      { rule_id: 'eccentric_fast', value: 0.5, flagged: true },
    ])
    const meta = { set_key: '1b4e28ba-2fa1-41d2-883f-0016d3cca427', exercise: 'bicep_curl', rep: 3, view: null, rules }
    expect(LiveRepMeta.safeParse(meta).success).toBe(true)
  })

  it('repRules：值量不到或不是有限數字送 null', () => {
    const r = rep('bicep_curl', {}, { upper_arm_still: null, slow_lower: Number.NaN })
    expect(repRules('bicep_curl', r).map((x) => x.value)).toEqual([null, 10, null])
  })
})

describe('關鍵幀的時間（後端的角色）', () => {
  it('先上後下（彎舉）：bottom＝到位、mid＝起點到到位的中點、top＝結束', () => {
    expect(keyframeTimes('bicep_curl', { start: 1, top: 2, end: 3.5 })).toEqual({ bottom: 2, mid: 1.5, top: 3.5 })
  })
  it('先下後上（深蹲）：mid＝到位到結束的中點', () => {
    expect(keyframeTimes('goblet_squat', { start: 1, top: 2, end: 3.5 })).toEqual({ bottom: 2, mid: 2.75, top: 3.5 })
  })
})

describe('後端的結果 → 每一項（照總結頁的 itemOutcome）', () => {
  const jev = LiveRepResult.parse(structuredClone(resultJev))

  it('agree 照規則、no_model_result 照規則（下放太快是規則一方說的）', () => {
    expect(modelRep('bicep_curl', jev)).toEqual({ upper_arm_still: 'ok', body_still: 'ok', slow_lower: 'fix' })
  })

  it('disagree（只有一邊說錯）算對；rule_only、not_visible 算看不清楚', () => {
    const checks = jev.checks.map((c) =>
      c.rule_id === 'eccentric_fast' ? { ...c, cross_check: { status: 'disagree' as const, reason_code: 'rule_model_disagree', can_say: false } } : c.rule_id === 'trunk_swing' ? { ...c, cross_check: { ...c.cross_check, status: 'rule_only' as const } } : c,
    )
    expect(modelRep('bicep_curl', { ...jev, checks })).toEqual({ upper_arm_still: 'ok', body_still: 'unknown', slow_lower: 'ok' })
  })

  it('模型判不了（model.judgeable 是 false）：null，只看規則', () => {
    expect(modelRep('bicep_curl', LiveRepResult.parse(structuredClone(resultTimeout)))).toBeNull()
  })

  it('applyModel：只換模型有看法的項目；沒有模型結果原樣', () => {
    const r = rep('bicep_curl', { slow_lower: 'fix', reach_top: 'fix' })
    const out = applyModel(r.checks, { slow_lower: 'ok' })
    expect(out.map((c) => `${c.id}:${c.outcome}`)).toEqual(['reach_top:fix', 'reach_bottom:ok', 'upper_arm_still:ok', 'body_still:ok', 'slow_lower:ok'])
    expect(applyModel(r.checks, null)).toBe(r.checks)
  })
})
