/**
 * 前端規則引擎（純函式）：逐幀骨架 → 用哪一側、平滑後的主角度、每一下（起點／到位／結束、檢查、分數）、現在的階段。
 * 即時頁每 0.15 秒拿累積的骨架整段重算一次；不需要鏡頭或模型就能測。
 */
import { EXERCISES, SWING_JUNK_DEG, type ExerciseConfig, type Joint } from './exercises'
import type { CheckResult, ExerciseId, Landmark, LiveAnalysis, Metric, PhaseKey, PoseFrame, Rep, Side } from './types'

/** MediaPipe Pose 的點編號：[左, 右]（即時頁畫 ①②③ 也用） */
export const LANDMARK: Record<Joint, [number, number]> = {
  shoulder: [11, 12],
  elbow: [13, 14],
  wrist: [15, 16],
  hip: [23, 24],
  knee: [25, 26],
  ankle: [27, 28],
}
/** 可見度低於這個不算 */
export const MIN_VISIBILITY = 0.5
/** 平滑：前後各幾幀的平均 */
const SMOOTH_HALF = 2
/** 角速度：隔幾幀算 */
const SPEED_GAP = 2
/** 階段：和幾幀前比，判斷往哪走 */
const PHASE_LOOKBACK = 3
/** 一下裡至少要有幾幀量得到，軀幹與上臂的值才算數 */
const MIN_SAMPLES = 3
/** settling：活動量比最大值少這麼多，或離最大值超過這麼久，就以最大值那刻結算 */
const SETTLE_DROP = 8
const SETTLE_SEC = 0.5
/** 起點：進 active 前，活動量還在 rest 期間最大值減這麼多（°）以內的最後一刻 */
const START_TOL = 3

type Pt = [number, number]

/** 點在畫面內、可見度 ≥ 0.5 才算；回傳像素座標。 */
function seen(p: Landmark[] | null, i: number, w: number, h: number): Pt | null {
  const q = p?.[i]
  if (!q) return null
  const [x, y, vis] = q
  return vis >= MIN_VISIBILITY && x >= 0 && x <= 1 && y >= 0 && y <= 1 ? [x * w, y * h] : null
}

const toDeg = (rad: number) => (rad * 180) / Math.PI

/** 在 b 的夾角 a-b-c（°）。 */
function angleAt(a: Pt, b: Pt, c: Pt): number | null {
  const [ux, uy, vx, vy] = [a[0] - b[0], a[1] - b[1], c[0] - b[0], c[1] - b[1]]
  const n = Math.hypot(ux, uy) * Math.hypot(vx, vy)
  return n ? toDeg(Math.acos(Math.max(-1, Math.min(1, (ux * vx + uy * vy) / n)))) : null
}

/** 軀幹（上→下）和垂直線的夾角（°，有正負：下端偏右是正）。 */
const tilt = (top: Pt, bottom: Pt) => toDeg(Math.atan2(bottom[0] - top[0], bottom[1] - top[1]))
const mid = (a: Pt, b: Pt): Pt => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]

/**
 * 前後對稱平均（最多各 SMOOTH_HALF 幀）；看不到的幀維持 null。
 * 靠近看不到的幀或資料尾端時，窗兩邊一起縮：不拿單邊的值去拉（剛入鏡那幀不會被後面舉起的角度拉低）。
 */
function smooth(xs: (number | null)[]): (number | null)[] {
  return xs.map((x, i) => {
    if (x == null) return null
    let sum = x
    let n = 1
    for (let k = 1; k <= SMOOTH_HALF; k++) {
      const [before, after] = [xs[i - k], xs[i + k]]
      if (before == null || after == null) break
      sum += before + after
      n += 2
    }
    return sum / n
  })
}

const present = (xs: (number | null)[]) => xs.filter((x): x is number => x != null)

/** 主角度三個點可見度加總比較高的那一側（照原始畫面）。 */
function pickSide(cfg: ExerciseConfig, frames: readonly PoseFrame[]): Side {
  const total = (k: 0 | 1) =>
    frames.reduce((acc, f) => acc + cfg.joints.reduce((s, j) => s + (f.p?.[LANDMARK[j][k]]?.[2] ?? 0), 0), 0)
  return total(0) >= total(1) ? 'left' : 'right'
}

export type AnalyzeOptions = {
  /**
   * 來源已經結束、不會再有新的幀（範例影片播完）時給 true。最後一下已經放回起點、還在等結算（settling）的話照樣算，
   * 結束點用到目前最放開的那一刻。平常要等「掉 8° 或過 0.5 秒」才結算，片子剛好停在那之前，最後一下就被丟掉。
   * 後端也是回到起點（exit 門檻）就計入、不等之後的幀（counting/state_machine.py）。門檻和規則都不變。
   */
  final?: boolean
}

export function analyze(exercise: ExerciseId, frames: readonly PoseFrame[], w: number, h: number, opts: AnalyzeOptions = {}): LiveAnalysis {
  const cfg = EXERCISES[exercise]
  const side = pickSide(cfg, frames)
  const k = side === 'left' ? 0 : 1
  const [ia, ib, ic] = cfg.joints.map((j) => LANDMARK[j][k])
  const rawAngle: (number | null)[] = []
  const rawArm: (number | null)[] = []
  const rawLean: (number | null)[] = []
  for (const f of frames) {
    const at = (i: number) => seen(f.p, i, w, h)
    const [a, b, c] = [at(ia), at(ib), at(ic)]
    rawAngle.push(a && b && c ? angleAt(a, b, c) : null)
    // 上臂和軀幹的夾角：同一側的肩到肘、肩到髖
    const [sh, el, hip] = [at(LANDMARK.shoulder[k]), at(LANDMARK.elbow[k]), at(LANDMARK.hip[k])]
    rawArm.push(sh && el && hip ? angleAt(hip, sh, el) : null)
    // 軀幹：兩肩中點到兩髖中點
    const [ls, rs] = LANDMARK.shoulder.map(at)
    const [lh, rh] = LANDMARK.hip.map(at)
    rawLean.push(ls && rs && lh && rh ? tilt(mid(ls, rs), mid(lh, rh)) : null)
  }
  const angle = smooth(rawAngle)
  const arm = smooth(rawArm)
  const lean = smooth(rawLean)
  const speed = angle.map((a, i) => {
    const b = angle[i - SPEED_GAP]
    const dt = i >= SPEED_GAP ? frames[i].t - frames[i - SPEED_GAP].t : 0
    return a == null || b == null || dt <= 0 ? null : (a - b) / dt
  })
  return {
    exercise,
    side,
    angle,
    stability: cfg.stability === 'upper_arm' ? arm : lean.map((x) => (x == null ? null : Math.abs(x))),
    speed,
    reps: countReps(cfg, frames, angle, arm, lean, opts.final ?? false),
    phase: phaseAt(cfg, angle),
  }
}

/** 活動量：down 型直接用角度；up 型用 180−角度。> rest＝回到起點，< active＝做到位。 */
const activity = (cfg: ExerciseConfig, a: number) => (cfg.dir === 'down' ? a : 180 - a)

function countReps(
  cfg: ExerciseConfig,
  frames: readonly PoseFrame[],
  angle: (number | null)[],
  arm: (number | null)[],
  lean: (number | null)[],
  final: boolean,
): Rep[] {
  // unknown → rest（活動量 > rest）→ active（< active）→ settling（又 > rest）→ 結算後回 rest 或 active。
  // 一回到 rest 門檻就結算的話，結束點還沒真的放到底，每一下都會被判「放到底沒過」；所以要等 settling。
  // final（來源結束）：最後還在 settling 的那一下也結算（見 AnalyzeOptions）。
  const reps: Rep[] = []
  // 用 as：狀態在 forEach 裡改，不讓 TS 把迴圈後（final 收尾）的 state 收窄成 'unknown'
  let state = 'unknown' as 'unknown' | 'rest' | 'active' | 'settling'
  let iStart = 0 // 起點：進 active 前最後一刻「活動量 ≥ rest 期間最大值 − START_TOL」（站久了不會停在雜訊尖峰）
  let iTop = 0 // 頂點：active 期間活動量最小的那一刻
  let iPeak = 0 // settling 期間最「放開」的那一刻＝這一下的結束
  let best = Infinity
  let peak = -Infinity // rest／settling 期間活動量的最大值
  const markTop = (v: number, i: number) => {
    best = v
    iTop = i
  }
  const markPeak = (v: number, i: number) => {
    peak = v
    iPeak = i
  }
  angle.forEach((a, i) => {
    // 只跑前後平滑窗都齊的幀：尾端的值下次重算還會變，拿來結算的話次數會來回跳
    if (a == null || i >= angle.length - SMOOTH_HALF) return
    const v = activity(cfg, a)
    if (state === 'unknown') {
      if (v <= cfg.rest) return
      state = 'rest'
      peak = v
      iStart = i
    } else if (state === 'rest') {
      peak = Math.max(peak, v)
      if (v >= peak - START_TOL) iStart = i
      if (v < cfg.active) {
        state = 'active'
        markTop(v, i)
      }
    } else if (state === 'active') {
      if (v < best) markTop(v, i)
      if (v > cfg.rest) {
        state = 'settling'
        markPeak(v, i)
      }
    } else {
      if (v > peak) markPeak(v, i)
      if (v < peak - SETTLE_DROP || frames[i].t - frames[iPeak].t > SETTLE_SEC || v < cfg.active) {
        reps.push(makeRep(cfg, frames, { angle, arm, lean }, iStart, iTop, iPeak))
        iStart = iPeak // 直接進 active 就從這裡算；回 rest 的話 peak 留著，起點照 START_TOL 往後移
        state = v < cfg.active ? 'active' : 'rest'
        if (state === 'active') markTop(v, i)
      }
    }
  })
  if (final && state === 'settling') reps.push(makeRep(cfg, frames, { angle, arm, lean }, iStart, iTop, iPeak))
  return reps
}

function makeRep(
  cfg: ExerciseConfig,
  frames: readonly PoseFrame[],
  series: Record<'angle' | 'arm' | 'lean', (number | null)[]>,
  iStart: number,
  iTop: number,
  iEnd: number,
): Rep {
  const seg = (xs: (number | null)[], from = iStart) => present(xs.slice(from, iEnd + 1))
  // 主角度只看頂點到結束：到位的極值就在頂點；回到起點的極值要看這一下自己有沒有放到底，不算上一下放到底的起點
  const angles = seg(series.angle, iTop)
  const arms = seg(series.arm)
  const leans = seg(series.lean)
  const [start, top, end] = [frames[iStart].t, frames[iTop].t, frames[iEnd].t]
  const swing = arms.length >= MIN_SAMPLES ? Math.max(...arms.map((x) => Math.abs(x - arms[0]))) : null
  const hasLean = leans.length >= MIN_SAMPLES
  const metrics: Record<Metric, number | null> = {
    min_angle: Math.min(...angles),
    max_angle: Math.max(...angles),
    upper_arm_swing: swing != null && swing <= SWING_JUNK_DEG ? swing : null,
    trunk_sway: hasLean ? Math.max(...leans) - Math.min(...leans) : null,
    trunk_tilt_max: hasLean ? Math.max(...leans.map(Math.abs)) : null,
    eccentric_sec: cfg.eccFirst ? top - start : end - top,
  }
  const checks = cfg.checks.map((spec): CheckResult => {
    const value = metrics[spec.metric]
    const pass = value == null ? null : spec.op === '<' ? value < spec.limit : spec.op === '>' ? value > spec.limit : value >= spec.limit
    return { ...spec, value, outcome: pass == null ? 'unknown' : pass ? 'ok' : 'fix' }
  })
  const fixes = checks.filter((c) => c.outcome === 'fix').length
  return { start, top, end, checks, score: Math.max(40, 100 - 15 * fixes) }
}

/** 最後一幀的階段：到位、在起點，或和前幾幀（看得到的最早那幀）比，判斷往哪走。 */
function phaseAt(cfg: ExerciseConfig, angle: (number | null)[]): PhaseKey | null {
  const i = angle.length - 1
  const a = angle[i]
  if (a == null) return null
  const v = activity(cfg, a)
  if (v < cfg.active) return cfg.phases[1]
  if (v > cfg.rest) return cfg.phases[3]
  const prev = angle.slice(Math.max(0, i - PHASE_LOOKBACK), i).find((x) => x != null)
  if (prev == null) return null
  return v < activity(cfg, prev) ? cfg.phases[0] : cfg.phases[2]
}
