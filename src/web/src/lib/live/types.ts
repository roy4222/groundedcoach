/**
 * 即時模式的共用型別：姿勢來源（T3b）輸出 `PoseFrame`，規則引擎（`engine.ts`）吃 `PoseFrame` 回 `LiveAnalysis`。
 * 引擎只回 key（檢查 id、階段 key），畫面上的字在 `strings.ts`。
 */

/** 一個骨架點：畫面相對座標 x、y（0–1，原點在左上角）與可見度 vis（0–1）。 */
export type Landmark = [x: number, y: number, vis: number]

/** 一幀骨架：t 是秒；p 是 MediaPipe Pose 的 33 個點，照原始畫面（不鏡像）；這幀找不到人是 null。 */
export type PoseFrame = { t: number; p: Landmark[] | null }

/** 徒手的三個（ROY-785 PR4）：深蹲、扶牆挺身、弓箭步。目錄上架前（PR5）只能直接開 `/live/<動作>`，選動作卡片不列。 */
export type ExerciseId = 'bicep_curl' | 'shoulder_press' | 'lateral_raise' | 'goblet_squat' | 'bent_over_row' | 'squat' | 'wall_push_up' | 'lunge'

export type Side = 'left' | 'right'

/** 階段 key。每個動作用其中 4 個：往到位走、到位、往起點走、在起點。 */
export type PhaseKey =
  | 'ascent' | 'top' | 'descent' | 'bottom' // 彎舉、側平舉（舉起／頂點／下放／底部）
  | 'press' | 'shoulder' // 肩推（推起／頂點／下放／肩高）
  | 'squat_down' | 'lowest' | 'stand_up' | 'standing' // 高腳杯深蹲、深蹲、弓箭步（下蹲／最低點／起身／站直）
  | 'pull' | 'release' // 划船（拉起／頂點／放下／底部）
  | 'lean_in' | 'near_wall' | 'push_away' | 'start_pos' // 扶牆挺身（靠向牆／最靠近牆／推回／起始姿勢）

export type CheckId =
  | 'reach_top' | 'reach_bottom' | 'upper_arm_still' | 'body_still' | 'slow_lower' // 彎舉
  | 'lockout' | 'reach_shoulder' | 'no_lean_back' // 肩推
  | 'shoulder_height' | 'not_too_high' | 'no_momentum' // 側平舉
  | 'depth' | 'chest_up' | 'slow_descent' // 高腳杯深蹲（depth、chest_up 深蹲也用；chest_up 弓箭步也用）
  | 'full_pull' | 'torso_stable' // 划船
  | 'shin_parallel' | 'hips_with_chest' // 深蹲
  | 'bend_enough' | 'body_straight' // 扶牆挺身
  | 'lunge_low' | 'shin_upright' // 弓箭步

/**
 * 每一下量的值。角度是 °，時間是秒。
 * - `upper_arm_swing`：上臂和軀幹的夾角在這一下內離起點最遠的差距
 * - `trunk_sway`：軀幹（兩肩中點到兩髖中點）和垂直線夾角的最大減最小；`trunk_tilt_max`：同一個夾角絕對值的最大
 * - `eccentric_sec`：下放時間（頂點到結束）；先下後上的動作是下蹲時間（起點到最低點）
 * ROY-785 PR4（徒手三個動作，量法照後端外掛 `src/groundedcoach/exercises/<動作>/features.py`）：
 * - `trunk_shin_diff`：到位那一幀（主角度最小）軀幹傾角和小腿傾角（膝→踝對垂直）差的絕對值（深蹲 trunk_shin_diff_deg）
 * - `hip_rise_ratio`：到位之後每幀「髖上升速度÷肩上升速度」，持續超過 0.2 秒的那段裡最小值的最大（沒有單位；深蹲 hip_shoulder_rise_ratio）
 * - `body_line_min`：肩-髖-踝的夾角（一直線 180°）這一下的最小（扶牆挺身 min_body_line）
 * - `front_thigh_min`：前腿大腿（髖→膝）高於水平的角度，這一下的最小（弓箭步 min_front_thigh_angle）
 * - `front_shin_tilt`：前腿大腿最低那一幀，前腿小腿往前傾的角度，膝在踝前面是正、後面是負（弓箭步 front_shin_tilt_deg，ROY-785 PR5b）
 *   前腿看不清楚、判不出面向時是 null（看不到）
 */
export type Metric =
  | 'min_angle'
  | 'max_angle'
  | 'upper_arm_swing'
  | 'trunk_sway'
  | 'trunk_tilt_max'
  | 'eccentric_sec'
  | 'trunk_shin_diff'
  | 'hip_rise_ratio'
  | 'body_line_min'
  | 'front_thigh_min'
  | 'front_shin_tilt'

/** ② 穩定度量：彎舉是上臂和軀幹的夾角，其他動作是軀幹傾角。 */
export type Stability = 'upper_arm' | 'trunk_tilt'

/** 一項檢查：`metric` 和 `limit` 比（`op` 和合約的 Op 同一組符號）。 */
export type CheckSpec = { id: CheckId; metric: Metric; op: '<' | '>' | '>='; limit: number }

/** ok 通過、fix 要改、unknown 看不到（量不到值）。 */
export type Outcome = 'ok' | 'fix' | 'unknown'

export type CheckResult = CheckSpec & { value: number | null; outcome: Outcome }

/**
 * 一下：起點／到位／結束時間（秒，同 PoseFrame.t）、每項檢查、分數（100 減每項要改 15，最低 40）。
 * ROY-796 C（細節、整組趨勢用，規則引擎給的；手寫的 Rep 可以不給）：
 * - rom：整下（起點到結束）主角度的最小、最大（°）。
 * - sym：左右差（°，兩側主角度幅度相差多少）。只有雙手一起做的動作（exercises.ts 的 bilateral）才量；
 *   量不到（側面拍、另一側看不清楚）是 null，不量的動作是 undefined。
 */
export type Rep = { start: number; top: number; end: number; checks: CheckResult[]; score: number; rom?: { min: number; max: number }; sym?: { diff: number } | null }

/**
 * 做到一半、還沒結算的這一下（ROY-796 第 2 個 PR）：
 * - start：起點；top：到目前為止的到位那刻（活動量最小），還沒到位（還沒進 active）是 null。
 * - pastTop：已經過了到位（從極值往回走 PEAK_RISE 度以上，或已經回到起點區在等結算）：頁面這時先送 peak（B）。
 * - checks：做到一半就看得出來的檢查（engine 的 isMidCheck），到目前為止的值和對錯：一超過門檻就提醒（A），不扣分。
 */
export type PendingRep = { start: number; top: number | null; pastTop: boolean; checks: CheckResult[] }

export type LiveAnalysis = {
  exercise: ExerciseId
  /** 用哪一側算主角度 */
  side: Side
  /** ① 平滑後的主角度（°），和輸入的幀一一對應；看不到是 null */
  angle: (number | null)[]
  /** ② 穩定度量（°，見 `Stability`），和輸入的幀一一對應 */
  stability: (number | null)[]
  /** ③ 角速度：主角度每秒變化（°/s，隔 2 幀算；正＝角度變大），和輸入的幀一一對應 */
  speed: (number | null)[]
  /** 已經結算的每一下（真的放到底才結算） */
  reps: Rep[]
  /** 最後一幀的階段；看不到是 null */
  phase: PhaseKey | null
  /** 做到一半、還沒結算的這一下（ROY-796）；在起點、看不到、來源結束（final）是 null。手寫的 analysis 可以不給 */
  pending?: PendingRep | null
}
