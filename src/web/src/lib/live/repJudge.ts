/**
 * 即時頁每一下問決策模型（ROY-781 第 3a 階段，`POST /api/live/reps`）用的純函式，不碰 React、不打網路：
 * - 瀏覽器規則 → 後端規則 id（meta.rules）；
 * - 這一下三張關鍵幀的時間（bottom、mid、top）；
 * - 後端回的檢查列 → 每一項算對、算錯、看不清楚（照總結頁的 `itemOutcome`，即時和總結頁同一張表）。
 * 設計：experiments/X18_live_judge/DESIGN.md §3.1、§3.2；格式：contracts/src/live_rep.ts。
 */
import type { z } from 'zod'
import type { LiveRepResult, LiveRepRule } from '@contracts/live_rep'
import type { ModelRep } from '@/lib/coach/live'
import { itemOutcome } from '@/lib/coach/summary'
import { EXERCISES } from './exercises'
import type { CheckId, CheckResult, ExerciseId, Rep } from './types'

type Result = z.output<typeof LiveRepResult>
export type RepRule = z.input<typeof LiveRepRule>

/**
 * 瀏覽器規則 → 後端規則 id（`src/groundedcoach/exercises/<動作>/rules.json` 的 form_checks[].id）。
 * 只對「同一件事、門檻一樣」的：瀏覽器是「通過條件」（例：上臂晃動 < 35°），後端是「要改條件」（> 35°），旗標＝瀏覽器說要改。
 * - 彎舉照 DESIGN §3.2；其他動作是同一個量（軀幹擺動、軀幹最大傾角）、同一個門檻的。
 * - 肩推不送（12/14 PM 代 Boss 決定）：兩條門檻一樣但量法不同（瀏覽器用肘角和軀幹擺動，後端用手臂上舉和後仰角），
 *   後端紀錄會掛錯量的名字；肩推只看瀏覽器規則，不問模型。
 * - 沒有對應的不送（例：到位、放到底、深蹲深度）：那幾項只看瀏覽器規則。
 * - 徒手三個動作（深蹲、扶牆挺身、弓箭步，ROY-785 PR4）不送、不問模型（同肩推）：三個都沒有決策模型的題庫，問了也沒有題。
 *   後端 judge_ask_live_rep 碰到空題庫不丟錯、不呼叫模型，回空的結果（只靠規則），紀錄寫 outcome no_questions（ROY-785 PR5a）。
 *   門檻和後端一樣，對照在 exercises.ts 的 MIRRORS（不送）。
 */
export const BACKEND_RULE: Record<ExerciseId, Partial<Record<CheckId, string>>> = {
  bicep_curl: { upper_arm_still: 'upper_arm_swing', body_still: 'trunk_swing', slow_lower: 'eccentric_fast' },
  shoulder_press: {},
  lateral_raise: { no_momentum: 'momentum' },
  goblet_squat: { chest_up: 'trunk_lean' },
  bent_over_row: { torso_stable: 'trunk_swing' },
  squat: {},
  wall_push_up: {},
  lunge: {},
}

/** 這個動作有沒有規則可以送（沒有就不問模型）。 */
export const hasBackendRules = (exercise: ExerciseId) => Object.keys(BACKEND_RULE[exercise]).length > 0

/**
 * 後端沒有決策模型題庫（`src/groundedcoach/exercises/<動作>/questions.json`）的動作：徒手三個（ROY-785 PR5b）。
 * 同意後每組影片照樣上傳給 AI 教練分析，但工作的決策模型那站跳過，關鍵幀不送模型；即時頁的同意框照實寫。
 * 和 BACKEND_RULE 不一樣：肩推即時頁不問模型（BACKEND_RULE 空的），但有題庫，上傳後每一下照樣送 3 張關鍵幀問決策模型。
 * 綁定測試讀後端資料夾比對。
 */
export const NO_QUESTION_BANK: ReadonlySet<ExerciseId> = new Set<ExerciseId>(['squat', 'wall_push_up', 'lunge'])

/**
 * 這一下送給後端的規則結果（meta.rules，照動作設定裡檢查的順序）。
 * 瀏覽器看不到（outcome unknown）的值一律送 null、旗標 false：後端記成看不到（unobservable），不會當成通過。
 */
export function repRules(exercise: ExerciseId, rep: Pick<Rep, 'checks'>): RepRule[] {
  const map = BACKEND_RULE[exercise]
  return rep.checks.flatMap((c) => {
    const ruleId = map[c.id]
    if (!ruleId) return []
    const value = c.outcome === 'unknown' || c.value == null || !Number.isFinite(c.value) ? null : c.value
    return [{ rule_id: ruleId, value, flagged: c.outcome === 'fix' }]
  })
}

export type KeyframeRole = 'bottom' | 'mid' | 'top'
export const KEYFRAME_ROLES: readonly KeyframeRole[] = ['bottom', 'mid', 'top']

/**
 * 這一下三張關鍵幀的時間（秒，同 Rep 的時間），角色照後端（`vision/keyframes.py`、DESIGN §3.1）：
 * bottom＝到位（主角度的極值，例：彎舉手肘彎到最小）、mid＝出力段的中點、top＝這一下結束回到起點。
 * 出力段：先上後下的動作（彎舉、肩推、側平舉、划船）是起點到到位；先下後上（深蹲）是到位到結束。
 */
export function keyframeTimes(exercise: ExerciseId, rep: Pick<Rep, 'start' | 'top' | 'end'>): Record<KeyframeRole, number> {
  const mid = EXERCISES[exercise].eccFirst ? (rep.top + rep.end) / 2 : (rep.start + rep.top) / 2
  return { bottom: rep.top, mid, top: rep.end }
}

/**
 * 到位就先送（ROY-796 phase peak）時已經有的關鍵幀：bottom（到位）一定有；mid 只有出力段在到位之前的動作才有
 * （彎舉、肩推、側平舉、划船；深蹲的出力段是起身，還沒發生）；top（這一下結束）都還沒發生。
 */
export function peakKeyframeTimes(exercise: ExerciseId, rep: Pick<Rep, 'start' | 'top'>): Partial<Record<KeyframeRole, number>> {
  return EXERCISES[exercise].eccFirst ? { bottom: rep.top } : { bottom: rep.top, mid: (rep.start + rep.top) / 2 }
}

/**
 * 後端的結果 → 這一下每一項（瀏覽器的檢查 id）怎麼算，照總結頁的 `itemOutcome`（第 5 輪定案，兩頁同一張表）：
 * agree、no_model_result 照規則；disagree（只有一邊說錯）算對；rule_only、not_visible、model_only 算看不清楚。
 * 模型判不了（model.judgeable 是 false）回 null：這一下只看規則。沒送的檢查不在結果裡（照瀏覽器規則）。
 */
export function modelRep(exercise: ExerciseId, result: Pick<Result, 'model' | 'checks'>): ModelRep | null {
  if (!result.model.judgeable) return null
  const out: ModelRep = {}
  for (const [check, ruleId] of Object.entries(BACKEND_RULE[exercise]) as [CheckId, string][]) {
    const row = result.checks.find((c) => c.rule_id === ruleId)
    if (row) out[check] = itemOutcome(row)
  }
  return out
}

/** 把模型的看法套到這一下的檢查上（顏色、分數、教練那一句都吃這個）；沒有模型結果就是瀏覽器規則原樣。 */
export function applyModel(checks: readonly CheckResult[], model: ModelRep | null | undefined): CheckResult[] {
  if (!model) return checks as CheckResult[]
  return checks.map((c) => {
    const o = model[c.id]
    return o === undefined || o === c.outcome ? c : { ...c, outcome: o }
  })
}
