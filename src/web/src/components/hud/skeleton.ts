/** 影片疊骨架舞台的純函式（不碰 React、不碰 DOM，vitest 用假的畫布 context 直接測）：影片矩形、裁切、投影、畫骨架。 */

/** 骨架點：畫面相對座標（0–1，照原始畫面，不受鏡像影響）＋可見度（0–1）。null＝這一幀沒有這個點。 */
export type Keypoint = { x: number; y: number; vis: number }
export type Size = { w: number; h: number }
export type Rect = { x: number; y: number; w: number; h: number }
export type Point = { x: number; y: number }
export type Bone = readonly [number, number]
export type SkeletonKind = 'mediapipe33' | 'coco17'
export type Fit = 'contain' | 'cover'
/** 骨架編號 ①②③：n 是第幾個，idx 是標在哪個點上。 */
export type Marker = { n: 1 | 2 | 3; idx: number }
/** 畫布不認 CSS 變數：舞台先把 --gc-* 讀成實際的值再傳進來。dot＝點的底色和編號的字色（--gc-stage）。 */
export type StageColors = { bone: string; boneHi: string; dot: string; marks: readonly [string, string, string]; font: string }
/** 畫骨架用到的畫布功能（真的 CanvasRenderingContext2D 符合；測試給假的）。 */
export type Ctx2D = Pick<
  CanvasRenderingContext2D,
  'save' | 'restore' | 'beginPath' | 'rect' | 'clip' | 'moveTo' | 'lineTo' | 'stroke' | 'arc' | 'fill' | 'fillText'
  | 'lineCap' | 'lineWidth' | 'strokeStyle' | 'fillStyle' | 'font' | 'textAlign' | 'textBaseline'
>

/** 身體的連線（不畫臉）：瀏覽器的 MediaPipe Pose 33 點、後端序列的 COCO 17 點。 */
export const BONES: Record<SkeletonKind, readonly Bone[]> = {
  mediapipe33: [[11, 12], [11, 13], [13, 15], [15, 17], [15, 19], [17, 19], [12, 14], [14, 16], [16, 18], [16, 20], [18, 20], [11, 23], [12, 24], [23, 24],
    [23, 25], [25, 27], [27, 29], [29, 31], [27, 31], [24, 26], [26, 28], [28, 30], [30, 32], [28, 32]],
  coco17: [[5, 6], [5, 7], [7, 9], [6, 8], [8, 10], [5, 11], [6, 12], [11, 12], [11, 13], [13, 15], [12, 14], [14, 16]],
}

/** 影片在框裡實際占的矩形（object-fit: contain 有黑邊；cover 比框大，超出的被裁掉）。兩種都置中，和 CSS 預設的 object-position 一樣。 */
export function videoRect(box: Size, media: Size, fit: Fit): Rect {
  const s = (fit === 'contain' ? Math.min : Math.max)(box.w / media.w, box.h / media.h)
  return { x: (box.w - media.w * s) / 2, y: (box.h - media.h * s) / 2, w: media.w * s, h: media.h * s }
}

/** 畫面上真的看得到影片的範圍＝影片矩形和框的交集；骨架裁在這裡面。 */
export function visibleRect(box: Size, v: Rect): Rect {
  const x = Math.max(0, v.x)
  const y = Math.max(0, v.y)
  return { x, y, w: Math.min(box.w, v.x + v.w) - x, h: Math.min(box.h, v.y + v.h) - y }
}

/**
 * 點 → 畫布座標。看不到（vis < 0.5）、在原始畫面外（0–1 外）、或落在看得到的範圍外的點回 null。
 * 鏡像只改畫的位置（對框的中線翻，和 CSS 的 scale-x: -1 一樣），不改輸入。
 */
export function projectPoints(points: readonly (Keypoint | null)[], boxW: number, video: Rect, clip: Rect, mirror: boolean): (Point | null)[] {
  return points.map((p) => {
    // 用「不在範圍內」判斷，NaN 也會被擋掉
    if (!p || !(p.vis >= 0.5) || !(p.x >= 0 && p.x <= 1 && p.y >= 0 && p.y <= 1)) return null
    const sx = video.x + p.x * video.w
    const x = mirror ? boxW - sx : sx
    const y = video.y + p.y * video.h
    return x >= clip.x && x <= clip.x + clip.w && y >= clip.y && y <= clip.y + clip.h ? { x, y } : null
  })
}

/** 畫骨架：裁在 clip 裡；兩端都在的線才畫；highlight 用加粗的強調色；①②③ 畫在點旁邊。unit＝框寬（決定線粗）。 */
export function drawSkeleton(ctx: Ctx2D, pts: readonly (Point | null)[], bones: readonly Bone[], o: { clip: Rect; unit: number; colors: StageColors; highlight?: readonly Bone[]; markers?: readonly Marker[] }) {
  ctx.save()
  ctx.beginPath()
  ctx.rect(o.clip.x, o.clip.y, o.clip.w, o.clip.h)
  ctx.clip()
  ctx.lineCap = 'round'
  const lines = (list: readonly Bone[], color: string, width: number) => {
    ctx.strokeStyle = color
    ctx.lineWidth = width
    ctx.beginPath()
    for (const [a, b] of list) {
      const p = pts[a]
      const q = pts[b]
      if (!p || !q) continue
      ctx.moveTo(p.x, p.y)
      ctx.lineTo(q.x, q.y)
    }
    ctx.stroke()
  }
  lines(bones, o.colors.bone, Math.max(3, o.unit / 260))
  lines(o.highlight ?? [], o.colors.boneHi, Math.max(5, o.unit / 160))
  const dot = (x: number, y: number, r: number, fill: string) => {
    ctx.beginPath()
    ctx.arc(x, y, r, 0, Math.PI * 2)
    ctx.fillStyle = fill
    ctx.fill()
  }
  ctx.lineWidth = 2
  ctx.strokeStyle = o.colors.bone
  for (const i of new Set(bones.flat())) {
    const p = pts[i]
    if (!p) continue
    dot(p.x, p.y, Math.max(4, o.unit / 200), o.colors.dot)
    ctx.stroke()
  }
  const r = Math.max(12, o.unit / 60)
  ctx.font = `700 ${r * 1.25}px ${o.colors.font || 'system-ui'}`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  for (const m of o.markers ?? []) {
    const p = pts[m.idx]
    if (!p) continue
    const color = o.colors.marks[m.n - 1]
    const mx = p.x + (m.n === 2 ? -3 : 3) * r // 拉一條引線到點旁邊，②放左邊免得三個疊在一起
    ctx.strokeStyle = color
    ctx.beginPath()
    ctx.moveTo(p.x, p.y)
    ctx.lineTo(mx, p.y)
    ctx.stroke()
    dot(mx, p.y, r, color)
    ctx.fillStyle = o.colors.dot
    ctx.fillText(String(m.n), mx, p.y + 1)
  }
  ctx.restore()
}

/** 舞台的一幀：算影片矩形和看得到的範圍，投影後畫骨架。回傳裁切範圍和投影後的點（給呼叫端或測試看）。 */
export function drawStage(
  ctx: Ctx2D,
  o: { box: Size; media: Size; fit: Fit; mirror: boolean; points: readonly (Keypoint | null)[]; skeleton: SkeletonKind; colors: StageColors; highlight?: readonly Bone[]; markers?: readonly Marker[] },
) {
  const video = videoRect(o.box, o.media, o.fit)
  const clip = visibleRect(o.box, video)
  const pts = projectPoints(o.points, o.box.w, video, clip, o.mirror)
  drawSkeleton(ctx, pts, BONES[o.skeleton], { clip, unit: o.box.w, colors: o.colors, highlight: o.highlight, markers: o.markers })
  return { clip, pts }
}
