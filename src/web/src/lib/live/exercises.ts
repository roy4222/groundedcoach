/**
 * 5 個動作的即時規則設定（Spec「即時模式」的完整設定表，原型實測過的值）。
 * 門檻照後端 rules.json 的意思但簡化過，只用骨架算得出來的量；畫面上標「前端規則，未查核」。
 */
import type { CheckSpec, ExerciseId, PhaseKey, Stability } from './types'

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
}

export const EXERCISE_IDS = Object.keys(EXERCISES) as ExerciseId[]
