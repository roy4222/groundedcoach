/** PROTOTYPE：版本 A「轉播 HUD」的共用元件（外殼、影片疊圖、右側面板各區塊）。即時頁和報告頁共用。 */
import { Dumbbell, History, LayoutDashboard, Radio, Settings, ShieldCheck, Upload } from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { NavLink } from 'react-router'
import '../prototype-live/prototype.css'

export type Status = 'ok' | 'fix' | 'unknown' | 'waiting'
export const SQ: Record<Status, string> = { ok: 'bg-lime-400', fix: 'bg-orange-400', unknown: 'bg-slate-500', waiting: 'bg-slate-700' }
const SEG: Record<Status, string> = { ok: 'bg-lime-400', fix: 'bg-orange-400', unknown: 'bg-slate-500', waiting: 'bg-slate-600/60' }
export const MARK_COLORS = ['#facc15', '#a3e635', '#4ade80', '#c084fc', '#38bdf8']

const NAV = [
  { to: '/proto', icon: LayoutDashboard, label: '總覽', end: true },
  { to: '/proto/live', icon: Radio, label: '即時' },
  { to: '/proto/upload', icon: Upload, label: '上傳' },
  { to: '/proto/history', icon: History, label: '紀錄' },
  { to: '/proto/exercises', icon: Dumbbell, label: '動作' },
]

export function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 z-[60] flex bg-black text-white">
      <nav className="flex w-[68px] shrink-0 flex-col items-center gap-1 border-r border-white/10 bg-[#0d0f16] py-3">
        <div className="font-cond mb-3 grid size-10 place-items-center rounded-lg bg-sky-400 text-lg font-bold text-black">GC</div>
        {NAV.map(({ to, icon: Icon, label, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            className={({ isActive }) =>
              `flex w-14 flex-col items-center gap-0.5 rounded-lg py-1.5 text-[11px] ${isActive ? 'bg-white/10 text-sky-300' : 'text-white/55 hover:bg-white/5 hover:text-white'}`
            }
          >
            <Icon className="size-5" />
            {label}
          </NavLink>
        ))}
        <div className="flex-1" />
        <NavLink
          to="/proto/settings"
          className={({ isActive }) => `flex w-14 flex-col items-center gap-0.5 rounded-lg py-1.5 text-[11px] ${isActive ? 'bg-white/10 text-sky-300' : 'text-white/55 hover:bg-white/5'}`}
        >
          <Settings className="size-5" />
          設定
        </NavLink>
      </nav>
      <div className="relative flex min-w-0 flex-1">{children}</div>
    </div>
  )
}

/** 一般頁面（總覽、紀錄…）的捲動內容區 */
export function Page({ title, sub, right, children }: { title: string; sub?: string; right?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex-1 overflow-y-auto bg-[#141724]">
      <div className="mx-auto max-w-6xl px-8 pb-24 pt-8">
        <header className="mb-6 flex items-end justify-between gap-4">
          <div>
            <h1 className="font-cond text-[44px] font-bold uppercase leading-none tracking-wide">{title}</h1>
            {sub && <p className="mt-2 text-[15px] text-white/60">{sub}</p>}
          </div>
          {right}
        </header>
        {children}
      </div>
    </div>
  )
}

export function Tile({ label, value, unit, note, accent = false }: { label: string; value: React.ReactNode; unit?: string; note?: React.ReactNode; accent?: boolean }) {
  return (
    <div className={`rounded-lg border bg-[#22263a] p-4 ${accent ? 'border-sky-400/70' : 'border-white/10'}`}>
      <div className="text-[13px] text-white/60">{label}</div>
      <div className="mt-1 flex items-baseline gap-1">
        <span className="font-cond text-[44px] font-bold leading-none tabular-nums">{value}</span>
        {unit && <span className="font-cond text-lg text-sky-400">{unit}</span>}
      </div>
      {note && <div className="mt-2 text-[13px] text-white/50">{note}</div>}
    </div>
  )
}

export function Panel({ children }: { children: React.ReactNode }) {
  return <aside className="w-[440px] shrink-0 overflow-y-auto bg-[#22263a]/95 px-5 pb-24 pt-4 backdrop-blur">{children}</aside>
}

export function Title({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div className="mb-2 flex items-end justify-between border-b border-white/10 pb-1">
      <h3 className="relative text-[15px] font-semibold tracking-wide text-white">
        {children}
        <span className="absolute -bottom-[5px] left-0 h-[3px] w-10 rounded bg-sky-400" />
      </h3>
      {right && <span className="font-cond text-sm text-white/60">{right}</span>}
    </div>
  )
}

export function Header({ en, sub, score, scoreUnit = '/100', scoreLabel }: { en: string; sub: string; score: React.ReactNode; scoreUnit?: string; scoreLabel?: string }) {
  return (
    <header className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="font-cond text-[40px] font-bold uppercase leading-none tracking-wide">{en}</h1>
        <p className="mt-1 text-[15px] text-white/70">{sub}</p>
      </div>
      <div className="shrink-0 text-right">
        <span className="font-cond text-[56px] font-bold leading-none tabular-nums">{score}</span>
        <span className="font-cond text-lg text-sky-400">{scoreUnit}</span>
        {scoreLabel && <div className="text-[11px] text-white/50">{scoreLabel}</div>}
      </div>
    </header>
  )
}

export type AdviceItem = { key: string; tone: 'ok' | 'fix' | 'info' | 'blocked'; tag: string; text: string; basis?: string; verified?: string }
export function AdviceBlock({ items, empty, right }: { items: AdviceItem[]; empty: string; right?: React.ReactNode }) {
  const [first, ...rest] = items
  const border = (t: AdviceItem['tone']) => (t === 'fix' ? 'border-orange-400' : t === 'ok' ? 'border-lime-400' : t === 'blocked' ? 'border-slate-500' : 'border-sky-400')
  const chip = (t: AdviceItem['tone']) => (t === 'fix' ? 'bg-orange-400' : t === 'ok' ? 'bg-lime-400' : t === 'blocked' ? 'bg-slate-400' : 'bg-sky-400')
  return (
    <section className="mt-4">
      <Title right={right}>AI 教練</Title>
      {first ? (
        <div className={`rounded-md border-l-4 bg-black/25 p-3 ${border(first.tone)}`}>
          <div className="mb-1 flex flex-wrap items-center gap-2 text-xs">
            <span className={`rounded px-1.5 py-0.5 font-semibold text-black ${chip(first.tone)}`}>{first.tag}</span>
            {first.verified && (
              <span className="inline-flex items-center gap-1 text-sky-300">
                <ShieldCheck className="size-3.5" /> {first.verified}
              </span>
            )}
          </div>
          <p className={`text-[17px] leading-snug ${first.tone === 'blocked' ? 'text-white/50 line-through' : ''}`}>{first.text}</p>
          {first.basis && <p className="mt-1 text-xs text-white/50">{first.basis}</p>}
        </div>
      ) : (
        <p className="text-sm text-white/50">{empty}</p>
      )}
      {rest.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1.5">
          {rest.map((a) => (
            <li key={a.key} className="flex gap-2 text-[13px] leading-snug">
              <span className={`mt-1 size-2 shrink-0 rounded-full ${chip(a.tone)}`} />
              <span className={a.tone === 'blocked' ? 'text-white/40 line-through' : 'text-white/75'}>
                <span className="text-white/45">{a.tag} · </span>
                {a.text}
                {a.verified && <span className="ml-1 text-sky-300/80">（{a.verified}）</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export function Phases({ names, active }: { names: readonly string[]; active: string }) {
  return (
    <div className="mt-4 grid grid-cols-4 gap-1">
      {names.map((p) => (
        <span key={p} className={`rounded py-1.5 text-center text-[15px] font-semibold ${active === p ? 'bg-sky-400 text-[#0b2a4a]' : 'bg-white/10 text-white/80'}`}>
          {p}
        </span>
      ))}
    </div>
  )
}

export type RepTile = { n: number; value: React.ReactNode; segs: Status[]; active?: boolean; dim?: boolean; note?: string; onClick?: () => void }
export function RepTiles({ tiles, empty = '還沒有完成的次數' }: { tiles: RepTile[]; empty?: string }) {
  const strip = useRef<HTMLDivElement | null>(null)
  const activeN = tiles.find((t) => t.active)?.n
  useEffect(() => {
    const el = strip.current?.querySelector<HTMLElement>(`[data-rep="${activeN}"]`)
    if (el && strip.current) strip.current.scrollTo({ left: el.offsetLeft - strip.current.offsetLeft - 140, behavior: 'smooth' })
  }, [activeN])
  return (
    <div ref={strip} className="mt-3 flex gap-2 overflow-x-auto pb-1">
      {tiles.map((r) => (
        <button
          key={r.n}
          data-rep={r.n}
          type="button"
          onClick={r.onClick}
          title={r.note}
          className={`w-[124px] shrink-0 rounded-md border bg-black/25 px-2.5 pb-2 pt-1.5 text-left ${r.active ? 'border-sky-400' : 'border-white/15'} ${r.dim ? 'opacity-45' : ''}`}
        >
          <div className="flex items-start justify-between">
            <span className="text-xs text-white/60">第 {r.n} 下</span>
            <span className="font-cond text-[30px] font-bold leading-none tabular-nums">{r.value}</span>
          </div>
          <div className="mt-1.5 flex gap-0.5">
            {r.segs.map((s, i) => (
              <span key={i} className={`h-1.5 flex-1 rounded-sm ${SEG[s]}`} />
            ))}
          </div>
          {r.note && <div className="mt-1 truncate text-[10px] text-white/45">{r.note}</div>}
        </button>
      ))}
      {!tiles.length && <p className="py-3 text-sm text-white/50">{empty}</p>}
    </div>
  )
}

/** 角度曲線：points 可以有 null（看不到就斷線）；bands 是每一下的時間範圍 */
export function Chart({
  points,
  bands,
  t,
  t0 = 0,
  t1,
  onSeek,
  height = 130,
  yMin = 0,
  yMax = 180,
}: {
  points: { t: number; v: number | null }[]
  bands: { a: number; b: number; n: number; tone?: Status }[]
  t: number
  t0?: number
  t1: number
  onSeek?: (s: number) => void
  height?: number
  yMin?: number
  yMax?: number
}) {
  const W = 600
  const H = height
  const span = Math.max(0.001, t1 - t0)
  const X = (s: number) => ((s - t0) / span) * W
  // 線只在資料或視窗變時重算（播放頭每幀動，線不用重畫）
  const { path, firstX, lastX } = useMemo(() => {
    let d = ''
    let pen = false
    let fx: number | null = null
    let lx = 0
    for (const p of points) {
      if (p.v == null || p.t < t0) {
        pen = false
        continue
      }
      const x = ((p.t - t0) / span) * W
      fx ??= x
      lx = x
      d += `${pen ? 'L' : 'M'}${x.toFixed(1)},${(H - 6 - ((p.v - yMin) / (yMax - yMin)) * (H - 20)).toFixed(1)}`
      pen = true
    }
    return { path: d, firstX: fx, lastX: lx }
  }, [points, t0, span, H, yMin, yMax])
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      className="block w-full cursor-pointer"
      style={{ height: H }}
      onClick={(e) => {
        const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect()
        onSeek?.(t0 + ((e.clientX - r.left) / r.width) * span)
      }}
    >
      {[0.25, 0.5, 0.75].map((f) => (
        <line key={f} x1={0} x2={W} y1={H * f} y2={H * f} stroke="rgba(255,255,255,.07)" strokeDasharray="3 4" vectorEffect="non-scaling-stroke" />
      ))}
      {bands
        .filter((b) => b.b >= t0)
        .map((b) => (
          <g key={b.n}>
            <rect x={X(Math.max(b.a, t0))} y={0} width={Math.max(1, X(b.b) - X(Math.max(b.a, t0)))} height={H} fill={b.tone === 'fix' ? 'rgba(251,146,60,.10)' : 'rgba(255,255,255,.06)'} />
            <text x={X(Math.max(b.a, t0)) + 3} y={12} fontSize={11} fill="rgba(255,255,255,.55)" style={{ fontFamily: 'Barlow Condensed, system-ui' }}>
              {b.n}
            </text>
          </g>
        ))}
      {path && <path d={`${path}L${lastX},${H}L${firstX ?? 0},${H}Z`} fill="rgba(56,189,248,.14)" />}
      <path d={path} fill="none" stroke="#38bdf8" strokeWidth={2} vectorEffect="non-scaling-stroke" />
      <line x1={X(t)} x2={X(t)} y1={0} y2={H} stroke="#fff" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

export function Details({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <details className="mt-4">
      <summary className="cursor-pointer select-none border-b border-white/10 pb-1 text-[15px] font-semibold text-white/70 hover:text-white">{title}</summary>
      {children}
    </details>
  )
}

export function BigNumber({ value, unit = '°', label, state }: { value: React.ReactNode; unit?: string; label: string; state: string }) {
  return (
    <section className="mt-3 flex items-end gap-3">
      <span className="font-cond text-[84px] font-bold leading-[0.85] tabular-nums">{value}</span>
      <span className="font-cond pb-1 text-2xl text-white/80">{unit}</span>
      <div className="pb-2 text-[15px]">
        <div className="text-white/70">{label}</div>
        <div className="font-semibold text-sky-400">{state}</div>
      </div>
    </section>
  )
}

export function NumberGrid({ title, items }: { title: string; items: [string, React.ReactNode][] }) {
  return (
    <section className="mt-4">
      <Title>{title}</Title>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
        {items.map(([k, v]) => (
          <div key={k}>
            <dt className="text-[13px] text-white/60">{k}</dt>
            <dd className="font-cond text-[28px] font-bold leading-tight tabular-nums">{v}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

export function LiveList({ items, right = '現在' }: { items: { n: number; color: string; label: string; value: string }[]; right?: string }) {
  return (
    <section className="mt-4">
      <Title right={right}>即時</Title>
      <ul className="flex flex-col gap-1.5">
        {items.map((m) => (
          <li key={m.label} className="flex items-center gap-2.5">
            <span className="font-cond grid size-6 place-items-center rounded-full text-sm font-bold text-black" style={{ background: m.color }}>
              {m.n}
            </span>
            <span className="flex-1 text-[15px]">{m.label}</span>
            <span className="font-cond text-[26px] font-bold leading-none tabular-nums" style={{ color: m.color }}>
              {m.value}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function CheckList({ title, right, items }: { title: string; right?: string; items: { key: string; label: string; rule?: string; value: string; status: Status; note?: string }[] }) {
  return (
    <section className="mt-4">
      <Title right={right}>{title}</Title>
      <ul className="flex flex-col gap-1.5">
        {items.map((c) => (
          <li key={c.key} className="text-[15px]">
            <div className="flex items-center gap-2.5">
              <span className={`size-3 shrink-0 rounded-sm ${SQ[c.status]}`} />
              <span className={`flex-1 ${c.status === 'waiting' ? 'text-white/50' : ''}`}>{c.label}</span>
              {c.rule && <span className="text-xs text-white/40">{c.rule}</span>}
              <span className={`font-cond w-20 text-right text-lg tabular-nums ${c.status === 'fix' ? 'text-orange-300' : c.status === 'ok' ? 'text-lime-300' : 'text-white/50'}`}>
                {c.status === 'waiting' ? '等待' : c.value}
              </span>
            </div>
            {c.note && <div className="ml-[22px] text-xs text-white/45">{c.note}</div>}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** 影片＋骨架疊圖。pts 是畫面相對座標（0–1），null＝看不到 */
export function Stage({
  videoRef,
  pts,
  bones,
  highlight = [],
  markers = [],
  mirror = false,
  fit = 'contain',
  className = '',
  children,
}: {
  videoRef: React.RefObject<HTMLVideoElement | null> | ((el: HTMLVideoElement | null) => void)
  pts: ({ x: number; y: number } | null)[] | null
  bones: [number, number][]
  highlight?: [number, number][]
  markers?: { n: number; color: string; idx: number }[]
  mirror?: boolean
  fit?: 'contain' | 'cover'
  className?: string
  children?: React.ReactNode
}) {
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const box = useRef<HTMLDivElement | null>(null)
  const vid = useRef<HTMLVideoElement | null>(null)
  useEffect(() => {
    const c = canvas.current
    const b = box.current
    const v = vid.current
    if (!c || !b) return
    const dpr = window.devicePixelRatio || 1
    const W = b.clientWidth
    const H = b.clientHeight
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) {
      c.width = Math.round(W * dpr)
      c.height = Math.round(H * dpr)
    }
    const g = c.getContext('2d')
    if (!g) return
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    g.clearRect(0, 0, W, H)
    if (!pts || !v || !v.videoWidth) return
    const vw = v.videoWidth
    const vh = v.videoHeight
    const s = fit === 'contain' ? Math.min(W / vw, H / vh) : Math.max(W / vw, H / vh)
    const ox = (W - vw * s) / 2
    const oy = (H - vh * s) / 2
    const xy = (i: number) => {
      const p = pts[i]
      if (!p) return null
      const x = ox + p.x * vw * s
      return [mirror ? W - x : x, oy + p.y * vh * s] as const
    }
    g.save()
    g.beginPath()
    g.rect(Math.max(0, ox), Math.max(0, oy), Math.min(W, vw * s), Math.min(H, vh * s))
    g.clip()
    g.lineCap = 'round'
    const line = (list: [number, number][], color: string, width: number) => {
      g.strokeStyle = color
      g.lineWidth = width
      for (const [a, b2] of list) {
        const p = xy(a)
        const q = xy(b2)
        if (!p || !q) continue
        g.beginPath()
        g.moveTo(p[0], p[1])
        g.lineTo(q[0], q[1])
        g.stroke()
      }
    }
    g.shadowColor = 'rgba(0,0,0,.5)'
    g.shadowBlur = 4
    line(bones, '#5eead4', Math.max(3, W / 260))
    line(highlight, '#fb923c', Math.max(5, W / 160))
    g.shadowBlur = 0
    const used = new Set(bones.flat())
    for (const i of used) {
      const p = xy(i)
      if (!p) continue
      g.beginPath()
      g.arc(p[0], p[1], Math.max(4, W / 200), 0, Math.PI * 2)
      g.fillStyle = '#0b0b0b'
      g.fill()
      g.lineWidth = 2
      g.strokeStyle = '#fff'
      g.stroke()
    }
    const r = Math.max(12, W / 60)
    for (const m of markers) {
      const p = xy(m.idx)
      if (!p) continue
      const dir = m.n % 2 ? 1 : -1
      const mx = p[0] + dir * r * 3
      g.strokeStyle = m.color
      g.lineWidth = 2
      g.beginPath()
      g.moveTo(p[0], p[1])
      g.lineTo(mx, p[1])
      g.stroke()
      g.beginPath()
      g.arc(mx, p[1], r, 0, Math.PI * 2)
      g.fillStyle = m.color
      g.fill()
      g.strokeStyle = '#111'
      g.stroke()
      g.fillStyle = '#111'
      g.font = `700 ${r * 1.25}px "Barlow Condensed", system-ui`
      g.textAlign = 'center'
      g.textBaseline = 'middle'
      g.fillText(String(m.n), mx, p[1] + 1)
    }
    g.restore()
  })
  const setRef = (el: HTMLVideoElement | null) => {
    vid.current = el
    if (typeof videoRef === 'function') videoRef(el)
    else videoRef.current = el
  }
  return (
    <div ref={box} className={`overflow-hidden bg-black ${/\babsolute\b/.test(className) ? '' : 'relative'} ${className}`}>
      <video ref={setRef} playsInline muted className={`absolute inset-0 size-full ${fit === 'contain' ? 'object-contain' : 'object-cover'} ${mirror ? '-scale-x-100' : ''}`} />
      <canvas ref={canvas} className="pointer-events-none absolute inset-0 size-full" />
      {children}
    </div>
  )
}

/** MediaPipe 33 點的骨架連線 */
export const MP_BONES: [number, number][] = [
  [11, 12], [11, 13], [13, 15], [12, 14], [14, 16], [11, 23], [12, 24], [23, 24], [23, 25], [25, 27], [24, 26], [26, 28],
]
/** COCO 17 點（後端序列）的骨架連線 */
export const COCO_BONES: [number, number][] = [
  [5, 6], [5, 7], [7, 9], [6, 8], [8, 10], [5, 11], [6, 12], [11, 12], [11, 13], [13, 15], [12, 14], [14, 16],
]
