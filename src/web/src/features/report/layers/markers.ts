import { jointVisible, toCanvas } from '../frames'
import type { Drawn, LayerDef } from './index'

/** 編號標在關節右上方這麼遠（CSS px），不蓋住關節本身。 */
export const MARKER_OFFSET = { x: 14, y: -14 }
const R = 10

/** 編號標記：照 angle_meta 的 marker（①②③）與 anchor（哪個關節），標在關節旁；關節看不到就不標。 */
export default {
  id: 'markers',
  order: 20,
  defaultOn: true,
  label: { en: 'Joint numbers', zh: '關節編號' },
  draw(ctx, frame, vp) {
    const drawn: Drawn = {}
    for (const meta of frame.angle_meta) {
      if (!meta.marker || !meta.anchor) continue
      const i = frame.keypoint_names.indexOf(meta.anchor)
      const p = frame.kp[i]
      if (i < 0 || !p || !jointVisible(frame, i)) continue
      const j = toCanvas(vp, p[0], p[1])
      const c = { x: j.x + MARKER_OFFSET.x, y: j.y + MARKER_OFFSET.y }
      ctx.beginPath()
      ctx.arc(c.x, c.y, R, 0, Math.PI * 2)
      ctx.fillStyle = 'rgba(255,255,255,0.95)'
      ctx.fill()
      ctx.lineWidth = 1.5
      ctx.strokeStyle = 'rgba(0,0,0,0.75)'
      ctx.stroke()
      ctx.fillStyle = '#111827'
      ctx.font = '600 13px system-ui, sans-serif'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(meta.marker, c.x, c.y + 0.5)
      drawn[meta.marker] = c
    }
    return drawn
  },
} satisfies LayerDef
