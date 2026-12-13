/** PROTOTYPE：影片＋骨架疊圖（編號標記對應右邊的即時數值）。 */
import { useEffect, useRef } from 'react'
import { BONES, MARKERS, seen, type Analysis, type Live, type SourceId } from './engine'

type Props = {
  videoRef: React.RefObject<HTMLVideoElement | null>
  an: Analysis | null
  live: Live | null
  source: SourceId
  fit?: 'contain' | 'cover'
  boneColor?: string
  className?: string
}

export function Stage({ videoRef, an, live, source, fit = 'contain', boneColor = '#5eead4', className = '' }: Props) {
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const box = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const c = canvas.current
    const b = box.current
    if (!c || !b) return
    const dpr = window.devicePixelRatio || 1
    const W = b.clientWidth
    const H = b.clientHeight
    if (c.width !== W * dpr || c.height !== H * dpr) {
      c.width = W * dpr
      c.height = H * dpr
    }
    const g = c.getContext('2d')
    if (!g) return
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    g.clearRect(0, 0, W, H)
    if (!an || !live?.frame?.p || source === 'camera') return
    const vw = an.pose.w
    const vh = an.pose.h
    const s = fit === 'contain' ? Math.min(W / vw, H / vh) : Math.max(W / vw, H / vh)
    const ox = (W - vw * s) / 2
    const oy = (H - vh * s) / 2
    const p = live.frame.p
    const xy = (i: number) => [ox + p[i][0] * vw * s, oy + p[i][1] * vh * s] as const
    const ok = (i: number) => seen(p[i], 0.35)
    g.save()
    g.beginPath()
    g.rect(Math.max(0, ox), Math.max(0, oy), Math.min(W, vw * s), Math.min(H, vh * s))
    g.clip()

    g.lineCap = 'round'
    g.lineWidth = Math.max(3, W / 260)
    g.strokeStyle = boneColor
    g.shadowColor = 'rgba(0,0,0,.5)'
    g.shadowBlur = 4
    for (const [a, b2] of BONES) {
      if (!ok(a) || !ok(b2)) continue
      const [x1, y1] = xy(a)
      const [x2, y2] = xy(b2)
      g.beginPath()
      g.moveTo(x1, y1)
      g.lineTo(x2, y2)
      g.stroke()
    }
    // 手臂那一側加粗上色（像參考圖的橘線）
    const side = an.side
    const arm: [number, number][] = [
      [side.sh, side.el],
      [side.el, side.wr],
    ]
    g.strokeStyle = '#fb923c'
    g.lineWidth = Math.max(5, W / 160)
    for (const [a, b2] of arm) {
      if (!ok(a) || !ok(b2)) continue
      const [x1, y1] = xy(a)
      const [x2, y2] = xy(b2)
      g.beginPath()
      g.moveTo(x1, y1)
      g.lineTo(x2, y2)
      g.stroke()
    }
    g.shadowBlur = 0
    for (let i = 11; i <= 28; i++) {
      if (!ok(i) || (i > 16 && i < 23)) continue
      const [x, y] = xy(i)
      g.beginPath()
      g.arc(x, y, Math.max(4, W / 200), 0, Math.PI * 2)
      g.fillStyle = '#0b0b0b'
      g.fill()
      g.lineWidth = 2
      g.strokeStyle = '#fff'
      g.stroke()
    }
    // 編號標記
    const at = { elbow: side.el, shoulder: side.sh, hip: side.hip, wrist: side.wr }
    const r = Math.max(13, W / 55)
    for (const m of MARKERS) {
      const j = at[m.joint]
      if (!ok(j)) continue
      const [x, y] = xy(j)
      const dir = m.n % 2 ? 1 : -1
      const mx = x + dir * r * 3.2
      const my = y
      g.strokeStyle = m.color
      g.lineWidth = 2
      g.beginPath()
      g.moveTo(x, y)
      g.lineTo(mx, my)
      g.stroke()
      g.beginPath()
      g.arc(mx, my, r, 0, Math.PI * 2)
      g.fillStyle = m.color
      g.fill()
      g.lineWidth = 2
      g.strokeStyle = '#111'
      g.stroke()
      g.fillStyle = '#111'
      g.font = `700 ${r * 1.25}px "Barlow Condensed", system-ui`
      g.textAlign = 'center'
      g.textBaseline = 'middle'
      g.fillText(String(m.n), mx, my + 1)
    }
    g.restore()
  })

  return (
    <div ref={box} className={`overflow-hidden bg-black ${/\babsolute\b/.test(className) ? '' : 'relative'} ${className}`}>
      <video
        ref={videoRef}
        playsInline
        muted
        className={`absolute inset-0 size-full ${fit === 'contain' ? 'object-contain' : 'object-cover'} ${source === 'camera' ? '-scale-x-100' : ''}`}
      />
      <canvas ref={canvas} className="pointer-events-none absolute inset-0 size-full" />
    </div>
  )
}

/** 角度曲線（SVG，不裝圖表套件）：每下一個色帶、播放頭，點了跳到那個時間。 */
export function AngleChart({
  an,
  t,
  onSeek,
  height = 120,
  stroke = '#38bdf8',
  fill = 'rgba(56,189,248,.18)',
  grid = 'rgba(255,255,255,.08)',
  band = 'rgba(255,255,255,.05)',
  label = 'rgba(255,255,255,.55)',
}: {
  an: Analysis
  t: number
  onSeek?: (s: number) => void
  height?: number
  stroke?: string
  fill?: string
  grid?: string
  band?: string
  label?: string
}) {
  const W = 600
  const H = height
  const d = an.duration || 1
  const X = (s: number) => (s / d) * W
  const Y = (a: number) => H - 8 - ((a - 20) / 160) * (H - 24)
  let path = ''
  let pen = false
  an.elbow.forEach((a, i) => {
    const s = an.pose.frames[i].t
    if (a == null) {
      pen = false
      return
    }
    path += `${pen ? 'L' : 'M'}${X(s).toFixed(1)},${Y(a).toFixed(1)}`
    pen = true
  })
  const area = path ? `${path}L${W},${H}L0,${H}Z` : ''
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      className="block w-full cursor-pointer"
      style={{ height: H }}
      onClick={(e) => {
        const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect()
        onSeek?.(((e.clientX - r.left) / r.width) * d)
      }}
    >
      {[60, 120, 180].map((a) => (
        <line key={a} x1={0} x2={W} y1={Y(a)} y2={Y(a)} stroke={grid} strokeDasharray="3 4" vectorEffect="non-scaling-stroke" />
      ))}
      {an.reps.map((r) => (
        <g key={r.n}>
          <rect x={X(r.tStart)} y={0} width={X(r.tEnd) - X(r.tStart)} height={H} fill={band} />
          <text x={X(r.tStart) + 4} y={12} fontSize={11} fill={label} style={{ fontFamily: 'Barlow Condensed, system-ui' }}>
            {r.n}
          </text>
        </g>
      ))}
      <path d={area} fill={fill} />
      <path d={path} fill="none" stroke={stroke} strokeWidth={2} vectorEffect="non-scaling-stroke" />
      <line x1={X(t)} x2={X(t)} y1={0} y2={H} stroke="#fff" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
    </svg>
  )
}
