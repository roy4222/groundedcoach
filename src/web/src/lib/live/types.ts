/**
 * 即時模式的共用型別：姿勢來源（T3b）輸出 `PoseFrame`，規則引擎（`engine.ts`）吃 `PoseFrame` 回 `LiveAnalysis`。
 * 引擎只回 key（檢查 id、階段 key），畫面上的字在 `strings.ts`。
 */

/** 一個骨架點：畫面相對座標 x、y（0–1，原點在左上角）與可見度 vis（0–1）。 */
export type Landmark = [x: number, y: number, vis: number]

/** 一幀骨架：t 是秒；p 是 MediaPipe Pose 的 33 個點，照原始畫面（不鏡像）；這幀找不到人是 null。 */
export type PoseFrame = { t: number; p: Landmark[] | null }

export type ExerciseId = 'bicep_curl' | 'shoulder_press' | 'lateral_raise' | 'goblet_squat' | 'bent_over_row'

export type Side = 'left' | 'right'

/** 階段 key。每個動作用其中 4 個：往到位走、到位、往起點走、在起點。 */
export type PhaseKey =
  | 'ascent' | 'top' | 'descent' | 'bottom' // 彎舉、側平舉（舉起／頂點／下放／底部）
  | 'press' | 'shoulder' // 肩推（推起／頂點／下放／肩高）
  | 'squat_down' | 'lowest' | 'stand_up' | 'standing' // 高腳杯深蹲（下蹲／最低點／起身／站直）
  | 'pull' | 'release' // 划船（拉起／頂點／放下／底部）

export type CheckId =
  | 'reach_top' | 'reach_bottom' | 'upper_arm_still' | 'body_still' | 'slow_lower' // 彎舉
  | 'lockout' | 'reach_shoulder' | 'no_lean_back' // 肩推
  | 'shoulder_height' | 'not_too_high' | 'no_momentum' // 側平舉
  | 'depth' | 'chest_up' | 'slow_descent' // 高腳杯深蹲
  | 'full_pull' | 'torso_stable' // 划船

/**
 * 每一下量的值。角度是 °，時間是秒。
 * - `upper_arm_swing`：上臂和軀幹的夾角在這一下內離起點最遠的差距
 * - `trunk_sway`：軀幹（兩肩中點到兩髖中點）和垂直線夾角的最大減最小；`trunk_tilt_max`：同一個夾角絕對值的最大
 * - `eccentric_sec`：下放時間（頂點到結束）；先下後上的動作是下蹲時間（起點到最低點）
 */
export type Metric = 'min_angle' | 'max_angle' | 'upper_arm_swing' | 'trunk_sway' | 'trunk_tilt_max' | 'eccentric_sec'

/** ② 穩定度量：彎舉是上臂和軀幹的夾角，其他動作是軀幹傾角。 */
export type Stability = 'upper_arm' | 'trunk_tilt'

/** 一項檢查：`metric` 和 `limit` 比（`op` 和合約的 Op 同一組符號）。 */
export type CheckSpec = { id: CheckId; metric: Metric; op: '<' | '>' | '>='; limit: number }

/** ok 通過、fix 要改、unknown 看不到（量不到值）。 */
export type Outcome = 'ok' | 'fix' | 'unknown'

export type CheckResult = CheckSpec & { value: number | null; outcome: Outcome }

/** 一下：起點／到位／結束時間（秒，同 PoseFrame.t）、每項檢查、分數（100 減每項要改 15，最低 40）。 */
export type Rep = { start: number; top: number; end: number; checks: CheckResult[]; score: number }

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
}
