import { jointVisible, toCanvas } from '../frames'
import type { Drawn, LayerDef } from './index'

/** MoveNet 17 點（COCO 順序）的連線。總結頁的關鍵幀疊圖（FocusFrame）也用這份。 */
export const EDGES: [number, number][] = [
  [0, 1], [0, 2], [1, 3], [2, 4],
  [5, 6], [5, 7], [7, 9], [6, 8], [8, 10],
  [5, 11], [6, 12], [11, 12],
  [11, 13], [13, 15], [12, 14], [14, 16],
]

/** 座標在 0–1 裡面（後端有時把畫面外的點夾在邊上，所以另外看 in_frame，見 jointVisible）。 */
const inside = (p: readonly number[]) => p[0]! >= 0 && p[0]! <= 1 && p[1]! >= 0 && p[1]! <= 1

/** 骨架：17 點連線；信心低或在畫面外的點不畫，連到它的線也不畫。 */
export default {
  id: 'skeleton',
  order: 10,
  defaultOn: true,
  label: { en: 'Skeleton', zh: '骨架' },
  draw(ctx, frame, vp) {
    const pts = frame.kp.map((p, i) => (jointVisible(frame, i) && inside(p) ? toCanvas(vp, p[0], p[1]) : null))
    ctx.lineCap = 'round'
    for (const [width, color] of [[6, 'rgba(0,0,0,0.55)'], [3, '#5eead4']] as const) {
      ctx.lineWidth = width
      ctx.strokeStyle = color
      ctx.beginPath()
      for (const [a, b] of EDGES) {
        const p = pts[a]
        const q = pts[b]
        if (!p || !q) continue
        ctx.moveTo(p.x, p.y)
        ctx.lineTo(q.x, q.y)
      }
      ctx.stroke()
    }
    const drawn: Drawn = {}
    pts.forEach((p, i) => {
      if (!p) return
      ctx.beginPath()
      ctx.arc(p.x, p.y, 4, 0, Math.PI * 2)
      ctx.fillStyle = '#ffffff'
      ctx.fill()
      ctx.lineWidth = 1.5
      ctx.strokeStyle = 'rgba(0,0,0,0.7)'
      ctx.stroke()
      drawn[frame.keypoint_names[i] ?? String(i)] = { x: p.x, y: p.y }
    })
    return drawn
  },
} satisfies LayerDef
