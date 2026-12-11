import type { Camera, KnownView, Pose2d, Pt } from './project'
import { VIEW_CAMERA } from './project'

/**
 * 把投影好的標準姿勢對到本人身上：髖中點當錨點、軀幹長（肩中點到髖中點）當比例。只平移和等比縮放，
 * 不轉（本人駝背、前傾時標準姿勢照樣直立，差別才看得出來）。
 *
 * 能不能對齊要看點有沒有落在畫面內，不能只看信心值：12/10 MediaPipe 實測，髖部 visibility 很高但點在畫面外。
 */

/** 本人的一個點，座標是畫布上的 CSS px。 */
export type UserPoint = Pt & { score: number; inFrame: boolean }
export type UserKeypoints = Record<string, UserPoint>

/** 影片在畫布上實際顯示的範圍（CSS px）。 */
export type Rect = { x: number; y: number; w: number; h: number }

/** 信心低於這個就當作看不到（跟 D8a8 的骨架圖層一樣）。 */
export const DEFAULT_MIN_SCORE = 0.3
/** 本人軀幹在畫面上短於這個（CSS px）就不對：太小，比例會亂跳。 */
export const MIN_TORSO_PX = 8

export const HIPS = ['left_hip', 'right_hip'] as const
export const SHOULDERS = ['left_shoulder', 'right_shoulder'] as const

/**
 * 序列的 17 點（(y, x, score)，畫面相對座標 0–1）→ 畫布 px。
 * 在畫面內＝後端的 in_frame 不是 false，而且座標嚴格在 0 和 1 之間（後端會把畫面外的點夾到邊上）。
 */
export function userKeypoints(
  kp: readonly (readonly number[])[],
  names: readonly string[],
  rect: Rect,
  inFrame?: readonly boolean[] | null,
): UserKeypoints {
  const out: UserKeypoints = {}
  names.forEach((name, i) => {
    const p = kp[i]
    if (!p || p.length < 3) return
    const [y, x, score] = p as [number, number, number]
    const inside = inFrame?.[i] !== false && x > 0 && x < 1 && y > 0 && y < 1
    out[name] = { x: rect.x + x * rect.w, y: rect.y + y * rect.h, score, inFrame: inside }
  })
  return out
}

const usable = (p: UserPoint | undefined, minScore: number): p is UserPoint => !!p && p.inFrame && p.score >= minScore

const mean = (pts: Pt[]): Pt => ({
  x: pts.reduce((s, p) => s + p.x, 0) / pts.length,
  y: pts.reduce((s, p) => s + p.y, 0) / pts.length,
})

/** 兩個點的左右（+1：a 在 b 右邊；−1：左邊；0：分不出來）。 */
function order(a: Pt | undefined, b: Pt | undefined, tolerance: number): -1 | 0 | 1 {
  if (!a || !b || Math.abs(a.x - b.x) <= tolerance) return 0
  return a.x > b.x ? 1 : -1
}

/**
 * 從本人的 2D 點判斷鏡頭方向（只看左右順序，不碰深度）：
 * - 左肩在右肩的右邊 → 人偶的左邊也放畫面右邊（正面、斜前方用）；肩看不到就看髖。
 * - 鼻子（看不到就用耳朵、眼睛）在肩中點的哪一邊 → 人面向哪邊（側面、斜前方用）。
 * 分不出來時用該視角的預設。
 */
export function cameraFor(view: KnownView, user: UserKeypoints, minScore = DEFAULT_MIN_SCORE): Camera {
  const ok = (name: string) => (usable(user[name], minScore) ? user[name] : undefined)
  const sh = SHOULDERS.map(ok)
  const hp = HIPS.map(ok)
  const torso = sh[0] && sh[1] && hp[0] && hp[1] ? Math.hypot(...diff(mean([sh[0], sh[1]]), mean([hp[0], hp[1]]))) : 0
  const tol = Math.max(2, torso * 0.05)
  const lr = order(sh[0], sh[1], tol) || order(hp[0], hp[1], tol)
  const shoulders = sh.filter((p): p is UserPoint => !!p)
  const face = ['nose', 'left_ear', 'right_ear', 'left_eye', 'right_eye'].map(ok).find((p) => p)
  const facing = shoulders.length ? order(face, mean(shoulders), tol) : 0
  if (view === 'front') return { yawDeg: 0, mirror: lr < 0 }
  if (view === 'side') return { yawDeg: 90, mirror: facing < 0 }
  const sx = lr || 1
  const sz = facing || 1
  return { yawDeg: VIEW_CAMERA['34'].yawDeg * sx * sz, mirror: sx < 0 }
}

const diff = (a: Pt, b: Pt): [number, number] => [a.x - b.x, a.y - b.y]

export type AlignReason = 'out_of_frame' | 'low_confidence' | 'too_small' | 'ghost_missing'

export type AlignResult =
  | { ok: true; points: Pose2d; anchor: Pt; scale: number; torsoPx: number }
  | { ok: false; reason: AlignReason; joints: string[] }

export type AlignOptions = {
  minScore?: number
  /**
   * 側面時遠側的髖、肩常被擋住：true＝左右各至少一個看得到就對（只用看得到的那幾個點）；
   * false（預設）＝兩髖兩肩都要看得到。
   */
  allowOneSide?: boolean
}

/**
 * 標準姿勢（projectPose 的結果）對到本人：回傳畫布上的點，或「無法對齊」和原因，不硬畫。
 * 錨點與軀幹長用同一組關節名稱量（例：只看得到右髖，兩邊都用右髖）。
 */
export function alignToUser(ghost2d: Pose2d, userKeypoints: UserKeypoints, opts: AlignOptions = {}): AlignResult {
  const minScore = opts.minScore ?? DEFAULT_MIN_SCORE
  const missing = [...HIPS, ...SHOULDERS].filter((n) => !ghost2d[n])
  if (missing.length) return { ok: false, reason: 'ghost_missing', joints: missing }
  const need = opts.allowOneSide ? 1 : 2
  const bad: { name: string; reason: 'out_of_frame' | 'low_confidence' }[] = []
  const pick = (names: readonly string[]) => {
    const good = names.filter((n) => usable(userKeypoints[n], minScore))
    // 只記「不夠用」的那一組（側面時髖夠了，就不把看不到的遠側髖當成原因）
    if (good.length < need)
      for (const n of names) {
        const p = userKeypoints[n]
        if (!good.includes(n)) bad.push({ name: n, reason: p && !p.inFrame ? 'out_of_frame' : 'low_confidence' })
      }
    return good
  }
  const hips = pick(HIPS)
  const shoulders = pick(SHOULDERS)
  if (bad.length) {
    // 畫面外優先講（信心值看起來沒問題、其實點在畫面外的情況）
    const reason = bad.some((b) => b.reason === 'out_of_frame') ? 'out_of_frame' : 'low_confidence'
    return { ok: false, reason, joints: bad.filter((b) => b.reason === reason).map((b) => b.name) }
  }

  const user = (names: string[]) => mean(names.map((n) => userKeypoints[n]!))
  const ghost = (names: string[]) => mean(names.map((n) => ghost2d[n]!))
  const anchorU = user(hips)
  const anchorG = ghost(hips)
  const torsoU = Math.hypot(...diff(user(shoulders), anchorU))
  const torsoG = Math.hypot(...diff(ghost(shoulders), anchorG))
  if (!(torsoG > 1e-6)) return { ok: false, reason: 'ghost_missing', joints: [...hips, ...shoulders] }
  if (torsoU < MIN_TORSO_PX) return { ok: false, reason: 'too_small', joints: [...hips, ...shoulders] }

  const scale = torsoU / torsoG
  const points: Pose2d = {}
  for (const [name, g] of Object.entries(ghost2d))
    points[name] = { x: anchorU.x + (g.x - anchorG.x) * scale, y: anchorU.y + (g.y - anchorG.y) * scale }
  return { ok: true, points, anchor: anchorU, scale, torsoPx: torsoU }
}
