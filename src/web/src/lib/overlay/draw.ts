import type { Pose2d, Pt } from './project'

/** 標準姿勢的連線（名稱跟後端關鍵點一樣；chest→head 是脖子）。 */
export const BODY_EDGES: readonly (readonly [string, string])[] = [
  ['left_shoulder', 'right_shoulder'],
  ['left_shoulder', 'left_elbow'],
  ['left_elbow', 'left_wrist'],
  ['right_shoulder', 'right_elbow'],
  ['right_elbow', 'right_wrist'],
  ['left_shoulder', 'left_hip'],
  ['right_shoulder', 'right_hip'],
  ['left_hip', 'right_hip'],
  ['left_hip', 'left_knee'],
  ['left_knee', 'left_ankle'],
  ['right_hip', 'right_knee'],
  ['right_knee', 'right_ankle'],
  ['chest', 'head'],
]

export type SkeletonStyle = {
  color: string
  /** 線寬（CSS px） */
  width: number
  /** 整副骨架的透明度 0–1（半透明的影子用） */
  alpha?: number
  /** 外框色（線外面再描一圈，淺色背景也看得到）；null＝不描 */
  outline?: string | null
  /** 關節圓點半徑；0＝不畫點 */
  joint?: number
  dash?: number[]
  edges?: readonly (readonly [string, string])[]
}

/**
 * 在畫布上畫一副骨架（points 是畫布 CSS px）。兩端都有點的線才畫。
 * 整副先畫在同一條路徑上再一次描邊，半透明時交叉處不會變深。回傳畫了的點（給測試與圖層的 Drawn）。
 */
export function drawSkeleton(ctx: CanvasRenderingContext2D, points: Pose2d, style: SkeletonStyle): Record<string, Pt> {
  const edges = (style.edges ?? BODY_EDGES).filter(([a, b]) => points[a] && points[b])
  const drawn: Record<string, Pt> = {}
  if (!edges.length) return drawn
  ctx.save()
  ctx.globalAlpha = style.alpha ?? 1
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  ctx.setLineDash(style.dash ?? [])
  const path = () => {
    ctx.beginPath()
    for (const [a, b] of edges) {
      ctx.moveTo(points[a]!.x, points[a]!.y)
      ctx.lineTo(points[b]!.x, points[b]!.y)
    }
  }
  const strokes: [string, number][] = style.outline ? [[style.outline, style.width + 3], [style.color, style.width]] : [[style.color, style.width]]
  for (const [color, width] of strokes) {
    path()
    ctx.strokeStyle = color
    ctx.lineWidth = width
    ctx.stroke()
  }
  for (const [a, b] of edges) {
    drawn[a] = { ...points[a]! }
    drawn[b] = { ...points[b]! }
  }
  if (style.joint) {
    ctx.setLineDash([])
    ctx.fillStyle = style.color
    for (const p of Object.values(drawn)) {
      ctx.beginPath()
      ctx.arc(p.x, p.y, style.joint, 0, Math.PI * 2)
      ctx.fill()
    }
  }
  ctx.restore()
  return drawn
}
