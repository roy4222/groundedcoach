import { splitTrack, type TrackPoint } from '@/lib/overlay/time'
import { repAt, toCanvas } from '../frames'
import type { Drawn, LayerDef } from './index'

/** 已播放的部分（黃）、還沒播的部分（白色虛線）。 */
export const PLAYED_COLOR = '#facc15'
const REST_COLOR = 'rgba(255,255,255,0.7)'
const OUTLINE = 'rgba(0,0,0,0.6)'

function stroke(ctx: CanvasRenderingContext2D, pts: { x: number; y: number }[], color: string, width: number, dash: number[] = []) {
  if (pts.length < 2) return
  ctx.setLineDash(dash)
  ctx.strokeStyle = color
  ctx.lineWidth = width
  ctx.beginPath()
  ctx.moveTo(pts[0]!.x, pts[0]!.y)
  for (const p of pts.slice(1)) ctx.lineTo(p.x, p.y)
  ctx.stroke()
}

/**
 * 手腕軌跡（C1 series 的 track；source 現在是 wrist，之後後端換成 dumbbell 這裡不用改）：
 * 畫這一下從開始到結束的路線，已播放的部分上色。座標是畫面相對位置，不換算成長度。
 * available 是 false 時不畫（原因寫在「軌跡」面板）。
 */
export default {
  id: 'wrist_path',
  order: 8,
  defaultOn: false,
  label: { en: 'Wrist path', zh: '手腕軌跡' },
  draw(ctx, _frame, vp, env) {
    const series = env.data.series
    const track = series?.track
    if (!series || !track?.available || !track.points.length) return {}
    const rep = repAt(series.reps, env.t)
    const t0 = rep?.t_start ?? track.points[0]!.t_sec
    const t1 = rep?.t_end ?? track.points[track.points.length - 1]!.t_sec
    const { played, rest, now } = splitTrack(track.points, t0, t1, env.t)
    const px = (p: TrackPoint) => toCanvas(vp, p.y, p.x)
    const playedPx = played.map(px)
    const restPx = rest.map(px)
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    stroke(ctx, restPx, OUTLINE, 4, [6, 6])
    stroke(ctx, restPx, REST_COLOR, 2, [6, 6])
    stroke(ctx, playedPx, OUTLINE, 7)
    stroke(ctx, playedPx, PLAYED_COLOR, 4)
    const all = [...played, ...rest]
    const drawn: Drawn = {}
    if (all.length) {
      drawn.start = px(all[0]!)
      drawn.end = px(all[all.length - 1]!)
    }
    if (now) {
      const p = px(now)
      ctx.setLineDash([])
      ctx.beginPath()
      ctx.arc(p.x, p.y, 5, 0, Math.PI * 2)
      ctx.fillStyle = PLAYED_COLOR
      ctx.fill()
      ctx.lineWidth = 1.5
      ctx.strokeStyle = OUTLINE
      ctx.stroke()
      drawn.now = p
    }
    return drawn
  },
} satisfies LayerDef
