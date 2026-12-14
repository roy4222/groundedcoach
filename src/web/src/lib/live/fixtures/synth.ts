/**
 * 合成骨架（只給測試用）：用幾何算出 MediaPipe 33 點，讓主角度照設計的曲線走。
 * engine.test.ts、bodyweight.test.ts（ROY-785 PR4）和 e2e/live-bodyweight.spec.ts 共用；Playwright 也直接 import 這個檔
 * （e2e 用 tsconfig.node.json 檢查，相對路徑要寫副檔名），所以只 import 沒有再 import 別的檔的 types.ts，Joint 在這裡再寫一次。
 *
 * Pose 的三個量每個動作意思不太一樣（主角度一定是 angle）：
 * - lean：軀幹（髖→肩）偏離垂直幾度，肩往前是正。扶牆挺身是髖相對腳踝往牆傾的角度（整個人斜靠向牆）。
 * - arm：彎舉、肩推、划船是上臂和軀幹的夾角；深蹲、弓箭步是（前腿）小腿往前傾幾度；
 *   扶牆挺身是身體在髖折幾度（0＝肩-髖-踝一直線，25＝身體直線剩 155°）；側平舉、高腳杯深蹲沒用到。
 */
import type { ExerciseId, Landmark, PoseFrame, Side } from '../types.ts'

/** 同 exercises.ts 的 Joint */
export type Joint = 'shoulder' | 'elbow' | 'wrist' | 'hip' | 'knee' | 'ankle'

export const W = 1280
export const H = 720
export const FPS = 30
export type Pt = [number, number]
/** 主角度、軀幹傾角、第三個量（見上面）（°） */
export type Pose = { angle: number; lean: number; arm: number }
/** 花 sec 秒線性走到這個姿勢 */
export type Key = Pose & { sec: number }
/** 一幀的身體：主角度那一側（near）的點；far 是另一側位置不一樣、也看得清楚的點（弓箭步的後腿） */
export type Body = Record<Joint, Pt> & { far?: Partial<Record<Joint, Pt>> }

export const IDX: Record<Joint, [left: number, right: number]> = {
  shoulder: [11, 12],
  elbow: [13, 14],
  wrist: [15, 16],
  hip: [23, 24],
  knee: [25, 26],
  ankle: [27, 28],
}
const rad = (d: number) => (d * Math.PI) / 180
/** 從 vertex 出發、和 vertex→from 夾 deg 度、長 len 的點 */
export function place(vertex: Pt, from: Pt, deg: number, len: number): Pt {
  const a = Math.atan2(from[1] - vertex[1], from[0] - vertex[0]) + rad(deg)
  return [vertex[0] + len * Math.cos(a), vertex[1] + len * Math.sin(a)]
}
/** 從 hip 往上、偏離垂直 deg 度、長 len 的點（軀幹） */
export const above = (hip: Pt, deg: number, len = 200): Pt => [hip[0] + len * Math.sin(rad(deg)), hip[1] - len * Math.cos(rad(deg))]
/** 從 bottom 往上、往前傾 deg 度、長 len 的點（小腿：腳踝 → 膝） */
const up = (bottom: Pt, deg: number, len: number): Pt => [bottom[0] + len * Math.sin(rad(deg)), bottom[1] - len * Math.cos(rad(deg))]

/** 每個動作的身體（像素座標）：主角度＝設計的 angle。人面向右（+x）。 */
export const BODY: Record<ExerciseId, (p: Pose) => Body> = {
  bicep_curl: ({ angle, lean, arm }) => {
    const hip: Pt = [640, 430]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, arm, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, angle, 100), knee: [640, 560], ankle: [640, 690] }
  },
  shoulder_press: ({ angle, lean, arm }) => {
    const hip: Pt = [640, 480]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, arm, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, angle, 100), knee: [640, 590], ankle: [640, 700] }
  },
  lateral_raise: ({ angle, lean }) => {
    const hip: Pt = [640, 480]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, angle, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, 175, 100), knee: [640, 590], ankle: [640, 700] }
  },
  goblet_squat: ({ angle, lean }) => {
    const ankle: Pt = [640, 680]
    const knee: Pt = [640, 540]
    const hip = place(knee, ankle, angle, 140)
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, 30, 80)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, 60, 70), knee, ankle }
  },
  bent_over_row: ({ angle, lean, arm }) => {
    const hip: Pt = [560, 450]
    const shoulder = above(hip, lean)
    const elbow = place(shoulder, hip, arm, 110)
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, angle, 100), knee: [600, 580], ankle: [560, 700] }
  },
  /** 深蹲：腳踝不動，小腿往前傾 arm 度，膝角＝angle（髖在膝的後上方），手往前平舉保持平衡 */
  squat: ({ angle, lean, arm: shin }) => {
    const ankle: Pt = [600, 690]
    const knee = up(ankle, shin, 150)
    const hip = place(knee, ankle, angle, 150)
    const shoulder = above(hip, lean)
    const elbow: Pt = [shoulder[0] + 90, shoulder[1] + 10]
    return { hip, shoulder, elbow, wrist: [elbow[0] + 80, elbow[1]], knee, ankle }
  },
  /** 扶牆挺身：腳踝不動，整個人往牆（+x）斜 lean 度；身體在髖折 arm 度；上臂水平伸向牆，肘角＝angle */
  wall_push_up: ({ angle, lean, arm: bend }) => {
    const ankle: Pt = [380, 690]
    const hip = up(ankle, lean, 330)
    const shoulder = above(hip, lean + bend)
    const elbow: Pt = [shoulder[0] + 110, shoulder[1]]
    return { hip, shoulder, elbow, wrist: place(elbow, shoulder, angle, 100), knee: [(hip[0] + ankle[0]) / 2, (hip[1] + ankle[1]) / 2], ankle }
  },
  /**
   * 弓箭步（原地，前腳在右邊）：前腿是 near 那一側，小腿往前傾 arm 度、膝角＝angle；後腿是 far 那一側（看得清楚），
   * 大腿從髖往後下方（站起來往後斜 15°、蹲到底垂直），後膝角也是 angle，小腿往後倒（蹲到底接近水平）。
   */
  lunge: ({ angle, lean, arm: shin }) => {
    const ankle: Pt = [760, 690]
    const knee = up(ankle, shin, 140)
    return lungeBody(ankle, knee, place(knee, ankle, angle, 150), angle, lean)
  },
}

/** 弓箭步：前腿的踝、膝和髖給好，接上身和後腿（後膝角＝angle，見 BODY.lunge）。 */
function lungeBody(ankle: Pt, knee: Pt, hip: Pt, angle: number, lean: number): Body {
  const shoulder = above(hip, lean)
  const elbow = place(shoulder, hip, 10, 110)
  const back = rad(Math.max(0, Math.min(15, ((angle - 90) / 80) * 15)))
  const backKnee: Pt = [hip[0] - 150 * Math.sin(back), hip[1] + 150 * Math.cos(back)]
  return { hip, shoulder, elbow, wrist: place(elbow, shoulder, 170, 100), knee, ankle, far: { knee: backKnee, ankle: place(backKnee, hip, -angle, 140) } }
}

/**
 * 弓箭步的另一種身體（ROY-785 PR5b，照後端 tests/exercises/test_lunge.py 的合成模型）：前腿大腿高於水平 arm 度（站直約 75、蹲到底 5），
 * 小腿跟著往下蹲從直立走到往前傾 phi 度（大腿 5° 時剛好 phi；負的＝膝在踝後面）；後腿照 BODY.lunge 接，後膝角＝angle。
 * 膝在踝後面時前膝角不會小於 130°（大腿要在膝上面），靠後腿計次：兩側可見度一樣時主角度挑左邊（visible 用預設的 right 時是後腿）。
 */
export const lungeShin =
  (phi: number) =>
  ({ angle, lean, arm: thigh }: Pose): Body => {
    const ankle: Pt = [760, 650]
    const knee = up(ankle, phi * Math.min(1, Math.max(0, (90 - thigh) / 85)), 140)
    return lungeBody(ankle, knee, [knee[0] - 150 * Math.cos(rad(thigh)), knee[1] - 150 * Math.sin(rad(thigh))], angle, lean)
  }

/** 33 點：visible 那一側 0.95；另一側只有肩、髖看得到（軀幹要用兩側），手腳 0.3；body.far 有的點用它的位置、0.95。 */
export function toFrame(t: number, body: Body, visible: Side): PoseFrame {
  const norm = ([x, y]: Pt, vis: number): Landmark => [x / W, y / H, vis]
  const p = Array.from({ length: 33 }, () => norm(body.shoulder, 0.95))
  for (const j of Object.keys(IDX) as Joint[]) {
    const [near, far] = visible === 'left' ? IDX[j] : [IDX[j][1], IDX[j][0]]
    p[near] = norm(body[j], 0.95)
    const other = body.far?.[j]
    p[far] = other ? norm(other, 0.95) : norm(body[j], j === 'shoulder' || j === 'hip' ? 0.95 : 0.3)
  }
  return { t, p }
}

/** angleNoise：每幀加在主角度上的雜訊（°）；body：不用這個動作預設的身體（例：lungeShin） */
export function synth(exercise: ExerciseId, keys: Key[], visible: Side = 'right', angleNoise = () => 0, body = BODY[exercise]): PoseFrame[] {
  const times = keys.reduce<number[]>((acc, k, i) => [...acc, i ? acc[i - 1] + k.sec : 0], [])
  const frames: PoseFrame[] = []
  for (let i = 0; i <= Math.round(times.at(-1)! * FPS); i++) {
    const t = i / FPS
    let k = 1
    while (k < keys.length - 1 && times[k] < t) k++
    const u = Math.min(1, Math.max(0, (t - times[k - 1]) / (times[k] - times[k - 1] || 1)))
    const mix = (f: keyof Pose) => keys[k - 1][f] + (keys[k][f] - keys[k - 1][f]) * u
    const pose = { angle: mix('angle') + angleNoise(), lean: mix('lean'), arm: mix('arm') }
    frames.push(toFrame(t, body(pose), visible))
  }
  return frames
}

/** 固定種子的亂數（mulberry32），回 [-1, 1) */
export function seeded(seed: number): () => number {
  let s = seed >>> 0
  return () => {
    s = (s + 0x6d2b79f5) >>> 0
    let x = Math.imul(s ^ (s >>> 15), s | 1)
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61)
    return (((x ^ (x >>> 14)) >>> 0) / 4294967296) * 2 - 1
  }
}

/** 每個點的 x、y 各加 ±px 像素的雜訊 */
export const shake = (frames: PoseFrame[], px: number, rand: () => number) =>
  frames.map((f) => ({ ...f, p: f.p!.map(([x, y, vis]): Landmark => [x + (rand() * px) / W, y + (rand() * px) / H, vis]) }))

/** 在起點停 0.6 s；每一下：1.0 s 走到 top、downSec（預設 1.5 s）回起點、停 1.0 s。第一下到位在 1.6 s、回到起點 3.1 s。 */
export function sequence(rest: Pose, tops: (Pose & { downSec?: number })[]): Key[] {
  const keys: Key[] = [{ sec: 0, ...rest }, { sec: 0.6, ...rest }]
  for (const { downSec = 1.5, ...top } of tops) keys.push({ sec: 1.0, ...top }, { sec: downSec, ...rest }, { sec: 1.0, ...rest })
  return keys
}

export const until = (frames: PoseFrame[], t: number) => frames.filter((f) => f.t <= t + 1e-9)
export const indexAt = (frames: PoseFrame[], t: number) => frames.findIndex((f) => Math.abs(f.t - t) < 1e-9)
