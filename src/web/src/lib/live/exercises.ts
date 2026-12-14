/**
 * 即時規則設定（Spec「即時模式」的完整設定表）。
 * 原本 5 個動作是原型實測過的值：門檻照後端 rules.json 的意思但簡化過，只用骨架算得出來的量；畫面上標「前端規則，未查核」。
 * 徒手 3 個（深蹲、扶牆挺身、弓箭步，ROY-785 PR4）門檻直接照後端 rules.json，見下面的說明。
 */
import type { CheckId, CheckSpec, ExerciseId, PhaseKey, Stability } from './types'

export type Joint = 'shoulder' | 'elbow' | 'wrist' | 'hip' | 'knee' | 'ankle'

export type ExerciseConfig = {
  /** 主角度：在中間那個點量的夾角 */
  joints: readonly [Joint, Joint, Joint]
  /** down：做動作時主角度變小；up：變大。活動量＝down 直接用角度，up 用 180−角度 */
  dir: 'down' | 'up'
  /** 活動量 > rest 算回到起點 */
  rest: number
  /** 活動量 < active 算做到位 */
  active: number
  /** 先下後上（深蹲）：前半段是離心，「慢慢蹲」看前半段 */
  eccFirst: boolean
  /** 往到位走、到位、往起點走、在起點 */
  phases: readonly [PhaseKey, PhaseKey, PhaseKey, PhaseKey]
  checks: readonly CheckSpec[]
  stability: Stability
  /**
   * 兩手（兩腳）一起做、左右應該一樣（ROY-796 C：正面拍時量左右差）。彎舉、划船常常單手做，不量（量了也不準）。
   * 不是門檻，不影響計次和對錯。
   */
  bilateral: boolean
}

/** 彎舉的上臂晃動超過這個角度，當成骨架亂跳（看不到）。只有彎舉量上臂晃動，側平舉、肩推不套。 */
export const SWING_JUNK_DEG = 80

const slowLower: CheckSpec = { id: 'slow_lower', metric: 'eccentric_sec', op: '>=', limit: 0.8 }

export const EXERCISES: Record<ExerciseId, ExerciseConfig> = {
  bicep_curl: {
    joints: ['shoulder', 'elbow', 'wrist'],
    dir: 'down',
    rest: 140,
    active: 75,
    eccFirst: false,
    phases: ['ascent', 'top', 'descent', 'bottom'],
    checks: [
      { id: 'reach_top', metric: 'min_angle', op: '<', limit: 60 },
      { id: 'reach_bottom', metric: 'max_angle', op: '>', limit: 150 },
      { id: 'upper_arm_still', metric: 'upper_arm_swing', op: '<', limit: 35 },
      { id: 'body_still', metric: 'trunk_sway', op: '<', limit: 10 },
      slowLower,
    ],
    stability: 'upper_arm',
    bilateral: false,
  },
  shoulder_press: {
    joints: ['shoulder', 'elbow', 'wrist'],
    dir: 'up',
    rest: 80,
    active: 40,
    eccFirst: false,
    phases: ['press', 'top', 'descent', 'shoulder'],
    checks: [
      { id: 'lockout', metric: 'max_angle', op: '>', limit: 125 },
      { id: 'reach_shoulder', metric: 'min_angle', op: '<', limit: 100 },
      { id: 'no_lean_back', metric: 'trunk_sway', op: '<', limit: 21 },
      slowLower,
    ],
    stability: 'trunk_tilt',
    bilateral: true,
  },
  lateral_raise: {
    joints: ['hip', 'shoulder', 'elbow'],
    dir: 'up',
    rest: 140,
    active: 110,
    eccFirst: false,
    phases: ['ascent', 'top', 'descent', 'bottom'],
    checks: [
      { id: 'shoulder_height', metric: 'max_angle', op: '>', limit: 75 },
      { id: 'not_too_high', metric: 'max_angle', op: '<', limit: 110 },
      { id: 'no_momentum', metric: 'trunk_sway', op: '<', limit: 10 },
      slowLower,
    ],
    stability: 'trunk_tilt',
    bilateral: true,
  },
  goblet_squat: {
    joints: ['hip', 'knee', 'ankle'],
    dir: 'down',
    rest: 150,
    active: 115,
    eccFirst: true,
    phases: ['squat_down', 'lowest', 'stand_up', 'standing'],
    checks: [
      { id: 'depth', metric: 'min_angle', op: '<', limit: 100 },
      { id: 'chest_up', metric: 'trunk_tilt_max', op: '<', limit: 45 },
      { id: 'slow_descent', metric: 'eccentric_sec', op: '>=', limit: 0.8 },
    ],
    stability: 'trunk_tilt',
    bilateral: true,
  },
  bent_over_row: {
    joints: ['shoulder', 'elbow', 'wrist'],
    dir: 'down',
    rest: 140,
    active: 105,
    eccFirst: false,
    phases: ['pull', 'top', 'release', 'bottom'],
    checks: [
      { id: 'full_pull', metric: 'min_angle', op: '<', limit: 100 },
      { id: 'torso_stable', metric: 'trunk_sway', op: '<', limit: 20 },
      slowLower,
    ],
    stability: 'trunk_tilt',
    bilateral: false,
  },
  /*
   * 徒手三個動作（ROY-785 PR4）：門檻、計次不簡化，直接照後端 rules.json（value_status proposed）。
   * - 計次：主角度＝後端 counter.feature，rest＝exit_threshold（回到起點）、active＝enter_threshold（到位），方向都是 down_then_up。
   * - 每條檢查對到後端一條 form_check：同一個量、同一個門檻；瀏覽器寫「通過條件」，後端寫「要改條件」，比較方向相反
   *   （綁定測試 bodyweight.test.ts 直接讀三個 rules.json 比對）。
   * - 不問決策模型（三個動作都沒有題庫，lib/live/repJudge.ts 的 BACKEND_RULE 是空的）。
   * - 都從側面拍。後端只在正面判的深蹲「膝蓋內夾」（knee_valgus）不放；後端沒有的「慢慢蹲」也不加。
   */
  squat: {
    joints: ['hip', 'knee', 'ankle'],
    dir: 'down',
    rest: 150,
    active: 130,
    eccFirst: true,
    phases: ['squat_down', 'lowest', 'stand_up', 'standing'],
    checks: [
      { id: 'depth', metric: 'min_angle', op: '<', limit: 100 }, // depth_shallow：min_knee > 100
      { id: 'chest_up', metric: 'trunk_tilt_max', op: '<', limit: 50 }, // trunk_lean：max_trunk_tilt > 50
      { id: 'shin_parallel', metric: 'trunk_shin_diff', op: '<', limit: 15 }, // trunk_shin_parallel：trunk_shin_diff_deg > 15
      { id: 'hips_with_chest', metric: 'hip_rise_ratio', op: '<', limit: 1.5 }, // hip_rise_first：hip_shoulder_rise_ratio > 1.5（連續 0.2 秒）
    ],
    stability: 'trunk_tilt',
    bilateral: true,
  },
  wall_push_up: {
    joints: ['shoulder', 'elbow', 'wrist'],
    dir: 'down',
    rest: 140,
    active: 130,
    eccFirst: true,
    phases: ['lean_in', 'near_wall', 'push_away', 'start_pos'],
    checks: [
      { id: 'bend_enough', metric: 'min_angle', op: '<', limit: 110 }, // shallow_bend：min_elbow > 110
      { id: 'body_straight', metric: 'body_line_min', op: '>=', limit: 160 }, // body_line_break：min_body_line < 160
    ],
    stability: 'trunk_tilt',
    bilateral: true,
  },
  lunge: {
    joints: ['hip', 'knee', 'ankle'],
    dir: 'down',
    rest: 150,
    active: 130,
    eccFirst: true,
    phases: ['squat_down', 'lowest', 'stand_up', 'standing'],
    checks: [
      { id: 'lunge_low', metric: 'front_thigh_min', op: '<', limit: 20 }, // lunge_depth：min_front_thigh_angle > 20
      { id: 'chest_up', metric: 'trunk_tilt_max', op: '<', limit: 25 }, // trunk_lean：max_trunk_tilt > 25
      { id: 'shin_upright', metric: 'front_shin_tilt', op: '<', limit: 35 }, // front_knee_forward：front_shin_tilt_deg > 35
    ],
    stability: 'trunk_tilt',
    bilateral: false,
  },
}

/**
 * 徒手三個動作的前端檢查 → 後端規則 id（`src/groundedcoach/exercises/<動作>/rules.json` 的 form_checks[].id）。
 * 只用來對照門檻（綁定測試）和寫文件；**不送後端**（送後端的對照是 lib/live/repJudge.ts 的 BACKEND_RULE，這三個是空的）。
 */
export const MIRRORS: Partial<Record<ExerciseId, Partial<Record<CheckId, string>>>> = {
  squat: { depth: 'depth_shallow', chest_up: 'trunk_lean', shin_parallel: 'trunk_shin_parallel', hips_with_chest: 'hip_rise_first' },
  wall_push_up: { bend_enough: 'shallow_bend', body_straight: 'body_line_break' },
  lunge: { lunge_low: 'lunge_depth', chest_up: 'trunk_lean', shin_upright: 'front_knee_forward' },
}

export const EXERCISE_IDS = Object.keys(EXERCISES) as ExerciseId[]
