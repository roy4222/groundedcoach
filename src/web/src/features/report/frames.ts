import type { Series } from './useAnalysisData'

/** 骨架點的信心低於這個就不畫、也當作「看不到」。 */
export const MIN_SCORE = 0.3

/**
 * session 的時間（每下起訖、關鍵幀）取到毫秒，series 的 t_sec 取到 0.1 毫秒：指的是同一幀，兩邊也可能差到半毫秒。
 * 離某一幀不到這麼多秒就當作就是那一幀，不和隔壁那幀內插。即時引擎的第 1 下從第一個看得到人的幀開始，
 * 報告一打開停在第 1 下開始（0.601），和前一幀（0.5001，沒抓到人）內插的話整副骨架都看不到（PM 第 3 輪第 3 項）。
 */
export const SAME_FRAME_SEC = 0.001

type Frame = Series['frames'][number]
type Point = Frame['kp'][number]

/** 給圖層畫的那一刻：關鍵點兩筆之間線性內插（序列可能只有每秒 15 筆）；角度用最近的那一幀。 */
export type OverlayFrame = {
  t_sec: number
  /** (y, x, score)，y／x 是畫面相對座標 0–1 */
  kp: Point[]
  angles: Frame['angles']
  /** 每個關節在不在畫面內（後端沒給是 null）；內插時兩幀都在才算在 */
  in_frame: boolean[] | null
  angle_meta: Series['angle_meta']
  keypoint_names: Series['keypoint_names']
}

/** 最後一個 t_sec ≤ t 的幀的索引（t 在第一幀之前回 0）。 */
function indexAt(frames: Frame[], t: number): number {
  let lo = 0
  let hi = frames.length - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (frames[mid]!.t_sec <= t) lo = mid
    else hi = mid - 1
  }
  return lo
}

/** 範例檔裡離 t 最近的那一幀（游標那一幀的數值用它，不內插）。 */
export function nearestFrame(series: Series, t: number): Frame | null {
  const { frames } = series
  if (frames.length === 0) return null
  const i = indexAt(frames, t)
  const a = frames[i]!
  const b = frames[i + 1]
  return b && Math.abs(b.t_sec - t) < Math.abs(a.t_sec - t) ? b : a
}

export function frameAt(series: Series, t: number): OverlayFrame | null {
  const { frames } = series
  if (frames.length === 0) return null
  const i = indexAt(frames, t)
  const a = frames[i]!
  const b = frames[i + 1]
  const base = { angle_meta: series.angle_meta, keypoint_names: series.keypoint_names }
  const near = nearestFrame(series, t)!
  if (!b || t - a.t_sec <= SAME_FRAME_SEC) return { ...base, t_sec: t, kp: a.kp, angles: near.angles, in_frame: a.in_frame ?? null }
  if (b.t_sec - t <= SAME_FRAME_SEC) return { ...base, t_sec: t, kp: b.kp, angles: near.angles, in_frame: b.in_frame ?? null }
  const w = Math.min(1, (t - a.t_sec) / (b.t_sec - a.t_sec))
  const kp = a.kp.map((p, k) => {
    const q = b.kp[k]!
    return [p[0] + (q[0] - p[0]) * w, p[1] + (q[1] - p[1]) * w, Math.min(p[2], q[2])] as Point
  })
  const in_frame =
    a.in_frame && b.in_frame ? a.in_frame.map((v, k) => v && b.in_frame![k] !== false) : (a.in_frame ?? b.in_frame ?? null)
  return { ...base, t_sec: t, kp, angles: near.angles, in_frame }
}

/** 這個關節在這一幀看不看得到（信心夠、在畫面內）。 */
export function jointVisible(frame: Frame | OverlayFrame, index: number): boolean {
  const p = frame.kp[index]
  if (!p || p[2] < MIN_SCORE) return false
  return frame.in_frame?.[index] !== false
}

type Span = { rep: number; t_start: number; t_end: number }
const EPS = 0.02

/** t 落在哪一下：最後一個已經開始的那一下；還沒開始就是第一下。 */
export function repAt<T extends Span>(reps: readonly T[], t: number): T | null {
  let found: T | null = null
  for (const r of reps) if (r.t_start - EPS <= t && (!found || r.t_start >= found.t_start)) found = r
  return found ?? reps[0] ?? null
}

/**
 * 分析畫面一打開要停的時間：最早開始的那一下「計入的」；都沒計入就用最早的那一下；沒有下數是 0。
 * 影片前幾秒常是片頭（全黑的 logo），停在 0 秒看不到人。
 */
export function firstRepStart(reps: readonly (Span & { counted?: boolean })[]): number {
  const counted = reps.filter((r) => r.counted !== false)
  const pool = counted.length ? counted : reps
  return pool.length ? Math.min(...pool.map((r) => r.t_start)) : 0
}

/** t 落在哪個階段（上升／頂點／下放／底部）；不在任何一下裡時回 null。 */
export function phaseAt(series: Series, t: number): Series['reps'][number]['phases'][number]['name'] | null {
  for (const r of series.reps) {
    if (t < r.t_start - EPS || t > r.t_end + EPS) continue
    for (const p of r.phases) if (t >= p.t_start - EPS && t <= p.t_end + EPS) return p.name
  }
  return null
}

/** 影片實際顯示的範圍（扣掉上下或左右的留白），單位是 CSS px。 */
export type Viewport = { x: number; y: number; w: number; h: number }

/** 0–1 的相對座標 → 畫布上的 CSS px。 */
export const toCanvas = (vp: Viewport, y: number, x: number) => ({ x: vp.x + x * vp.w, y: vp.y + y * vp.h })

/** 影片在框裡 object-fit: contain 時，實際顯示的範圍（扣掉留白）。 */
export function containRect(boxW: number, boxH: number, mediaW: number, mediaH: number): Viewport {
  const scale = Math.min(boxW / mediaW, boxH / mediaH)
  const w = mediaW * scale
  const h = mediaH * scale
  return { x: (boxW - w) / 2, y: (boxH - h) / 2, w, h }
}

type Pt = { x: number; y: number }
type Box = { x: number; y: number; w: number; h: number }

/** 人四周留白（佔人的高或寬的比例）。 */
const PAD = 0.14

/**
 * 卡片裡的正方形要框哪一塊（圖的像素座標）：看得到的骨架點圍起來、四周留白、補成正方形，盡量不超出圖。
 * 橫拍時人只佔畫面中間一小塊，不裁的話圈起來的關節太小。看得到的點不到 2 個時框整張圖。
 */
export function cropBox(pts: readonly (Pt | null)[], W: number, H: number): Box {
  const seen = pts.filter((p): p is Pt => p !== null)
  if (seen.length < 2) {
    const s = Math.max(W, H)
    return { x: (W - s) / 2, y: (H - s) / 2, w: s, h: s }
  }
  const xs = seen.map((p) => p.x)
  const ys = seen.map((p) => p.y)
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  // 人很小（離鏡頭很遠）時不放大到糊掉：至少框圖短邊的三成
  const s = Math.max(Math.max(x1 - x0, y1 - y0) * (1 + 2 * PAD), 0.3 * Math.min(W, H))
  const fit = (c: number, len: number) => (s >= len ? (len - s) / 2 : Math.min(Math.max(c - s / 2, 0), len - s))
  return { x: fit((x0 + x1) / 2, W), y: fit((y0 + y1) / 2, H), w: s, h: s }
}
