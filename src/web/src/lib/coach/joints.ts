/**
 * 總結頁「做得好／要改」那張關鍵幀要圈哪裡（ROY-782）：一條規則對到幾個關節和骨段，和用哪一張關鍵幀。
 * - 關節照各動作 rules.json 的 required_joints 挑「這條規則在看的那幾個」（required_joints 是算特徵要用到的點，
 *   有些只是當基準，例如彎舉的上臂晃動要 hip 當基準，但要圈的是上臂和手肘）。
 * - 名稱不分左右（shoulder、elbow…），畫的時候兩邊都找，看得到的才畫（側拍時另一邊常常看不到）。
 * - role：用這一下的哪一張關鍵幀（bottom／mid／top，session 的 keyframes[].role），挑最看得出這個毛病的那一刻。
 * 只放後端規則的代號（報告的 rule_id）；對不到時回 null，呼叫端只畫骨架、不圈。
 */
export type Role = 'bottom' | 'mid' | 'top'
export type Focus = { role: Role; joints: string[]; bones: [string, string][] }

const f = (role: Role, joints: string[], bones: [string, string][] = []): Focus => ({ role, joints, bones })

const UPPER_ARM: [string, string] = ['shoulder', 'elbow']
const FOREARM: [string, string] = ['elbow', 'wrist']
const TORSO: [string, string] = ['shoulder', 'hip']
const THIGH: [string, string] = ['hip', 'knee']
const SHIN: [string, string] = ['knee', 'ankle']
const LEG: [string, string] = ['hip', 'ankle'] // 扶牆挺身的身體直線只量肩-髖-踝，膝蓋不算

export const FOCUS: Record<string, Record<string, Focus>> = {
  bicep_curl: {
    upper_arm_swing: f('top', ['elbow'], [UPPER_ARM]),
    trunk_swing: f('top', ['shoulder', 'hip'], [TORSO]),
    elbow_flare: f('top', ['elbow'], [UPPER_ARM]),
    eccentric_fast: f('mid', ['elbow', 'wrist'], [FOREARM]),
  },
  shoulder_press: {
    no_lockout: f('top', ['elbow'], [UPPER_ARM, FOREARM]),
    uneven_arms: f('top', ['wrist'], [FOREARM]),
    lean_back: f('top', ['shoulder', 'hip'], [TORSO]),
    drift_forward: f('top', ['wrist'], [FOREARM]),
  },
  lateral_raise: {
    raise_too_high: f('top', ['elbow'], [UPPER_ARM]),
    shrug: f('top', ['shoulder', 'ear']),
    momentum: f('mid', ['shoulder', 'hip'], [TORSO]),
    elbow_bend_changes: f('top', ['elbow'], [UPPER_ARM, FOREARM]),
  },
  goblet_squat: {
    depth_shallow: f('bottom', ['hip', 'knee'], [THIGH]),
    trunk_lean: f('bottom', ['shoulder', 'hip'], [TORSO]),
    hip_rise_first: f('mid', ['hip', 'shoulder'], [TORSO]),
  },
  squat: {
    depth_shallow: f('bottom', ['hip', 'knee'], [THIGH]),
    trunk_lean: f('bottom', ['shoulder', 'hip'], [TORSO]),
    trunk_shin_parallel: f('bottom', ['hip', 'knee'], [TORSO, SHIN]),
    hip_rise_first: f('mid', ['hip', 'shoulder'], [TORSO]),
    knee_valgus: f('bottom', ['knee'], [SHIN]),
  },
  bent_over_row: {
    torso_upright: f('mid', ['shoulder', 'hip'], [TORSO]),
    trunk_swing: f('top', ['shoulder', 'hip'], [TORSO]),
    short_pull: f('top', ['elbow'], [UPPER_ARM]),
    shrug: f('top', ['shoulder', 'ear']),
  },
  wall_push_up: {
    shallow_bend: f('bottom', ['elbow'], [UPPER_ARM, FOREARM]),
    body_line_break: f('bottom', ['shoulder', 'hip', 'ankle'], [TORSO, LEG]),
  },
  // 弓箭步：前腿是哪條由後端每幀判斷（不看左右），這裡不分左右，兩條腿都圈
  lunge: {
    lunge_depth: f('bottom', ['hip', 'knee'], [THIGH]),
    trunk_lean: f('bottom', ['shoulder', 'hip'], [TORSO]),
    front_knee_forward: f('bottom', ['knee', 'ankle'], [SHIN]),
  },
}

export function focusFor(exercise: string, ruleId: string): Focus | null {
  return FOCUS[exercise]?.[ruleId] ?? null
}

/** 不分左右的名稱 → 骨架點名稱（MoveNet 17 點：nose、left_shoulder…）。nose 沒有左右。 */
export const sided = (name: string): string[] => (name === 'nose' ? ['nose'] : [`left_${name}`, `right_${name}`])
