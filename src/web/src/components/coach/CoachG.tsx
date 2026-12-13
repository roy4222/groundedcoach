/**
 * Coach G（ROY-783）：AI 教練的頭像，所有回饋都從他頭上的對話框講。外型照 gc-coach 的 coach-avatar-B-v3 平面版：
 * 純色圓球（#0f766e）、平的萊姆綠頭帶（#a3e635）加深綠閃電、右邊兩條綁帶尾巴、白色膠囊眼睛；不用漸層、不做 3D 光影。
 *
 * 動作在 motion.ts（純函式）；這裡用一個 requestAnimationFrame 迴圈把每一幀的姿勢直接寫進 SVG，不經過 React 重畫。
 * - lookAt 沒給：眼睛跟著游標（最近 2 秒動過的滑鼠）；手機沒有游標，就東張西望。
 * - lookAt 給點（畫面座標 px）或每幀呼叫的函式：看著那個點（即時頁看畫面裡的人）；回 null 就東張西望。
 * - reaction 換成新的 id（同一個 id 只反應一次，不管物件是不是新的）：good＝跳起來、彎月眼、臉紅、冒煙火；bad＝搖頭、皺眉。
 * - mood 'sleepy'：半瞇眼（休息時）。點一下：嚇一跳。
 * - 系統設定 prefers-reduced-motion：不浮動、不跳、不搖、不冒煙火，只留表情和眼神。
 * say 有東西時，對話框從頭上冒出來；sayExtra 放在句子下面（連結、按鈕）。
 */
import { useEffect, useId, useRef, type ReactNode } from 'react'
import { initialMotion, poke, react, step, type BaseMood, type Pose } from './motion'
import { COACH_NAME } from './name'
import { SpeechBubble, type BubbleTone } from './SpeechBubble'
import './coach.css'

/** 畫面座標（px，和 clientX／clientY 同一套） */
export type LookAt = { x: number; y: number }
export type CoachGReaction = { kind: 'good' | 'bad'; id: number }

export type CoachGProps = {
  /** 圓球的寬（px），預設 96 */
  size?: number
  mood?: BaseMood
  /** 一次性的反應：id 換了就再做一次 */
  reaction?: CoachGReaction | null
  /** 眼睛看哪裡：沒給＝跟著游標；固定的點或每幀呼叫的函式（回 null＝東張西望） */
  lookAt?: LookAt | null | (() => LookAt | null)
  say?: ReactNode
  sayTone?: BubbleTone
  sayExtra?: ReactNode
  /** 小字的對話框（手機浮在影片上） */
  compact?: boolean
  showName?: boolean
  className?: string
}

const GREEN = '#0f766e'
const LIME = '#a3e635'
const SPARK_COLORS = ['#22c55e', '#a3e635', '#facc15', '#38bdf8']
/** 滑鼠這麼久沒動，就改成東張西望 */
const POINTER_IDLE_MS = 2000

const reducedMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

export function CoachG({ size = 96, mood = 'idle', reaction = null, lookAt, say, sayTone = 'info', sayExtra, compact = false, showName = true, className = '' }: CoachGProps) {
  const svgRef = useRef<SVGSVGElement>(null)
  const sparkRef = useRef<HTMLDivElement>(null)
  const state = useRef(initialMotion())
  const props = useRef({ mood, lookAt })
  useEffect(() => {
    props.current = { mood, lookAt }
  }, [mood, lookAt])
  const clip = `coach-g-ball-${useId().replace(/:/g, '')}`

  // 比 id 不比物件：父元件每次重畫都會給一個新物件（即時頁每幀重畫），同一個 id 只反應一次
  const lastReaction = useRef<number | null>(null)
  useEffect(() => {
    if (!reaction || reaction.id === lastReaction.current) return
    lastReaction.current = reaction.id
    react(state.current, reaction.kind, performance.now())
    if (reaction.kind === 'good' && !reducedMotion()) burst(sparkRef.current)
  }, [reaction])

  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    const q = (sel: string) => svg.querySelector<SVGElement>(`[data-g="${sel}"]`)!
    const parts = { body: q('body'), shadow: q('shadow'), face: q('face'), logo: q('logo'), band: q('band'), t1: q('t1'), t2: q('t2') }
    const eyes = [...svg.querySelectorAll<SVGGElement>('[data-g="eye"]')]
    const blush = [...svg.querySelectorAll<SVGElement>('[data-g="blush"]')]
    const pointer = { x: 0, y: 0, at: -Infinity }
    const onPointer = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse') return
      pointer.x = e.clientX
      pointer.y = e.clientY
      pointer.at = performance.now()
    }
    window.addEventListener('pointermove', onPointer, { passive: true })
    const t0 = performance.now()
    let last = t0
    let rect = svg.getBoundingClientRect()
    let rectAt = t0
    let raf = 0

    const frame = (now: number) => {
      const k = Math.min(3, (now - last) / 16.7)
      last = now
      if (now - rectAt > 500) {
        rect = svg.getBoundingClientRect()
        rectAt = now
      }
      const { lookAt: look, mood: base } = props.current
      const point = look === undefined ? (now - pointer.at < POINTER_IDLE_MS ? pointer : null) : typeof look === 'function' ? look() : look
      const target = point
        ? { x: ((point.x - (rect.left + rect.width / 2)) / (innerWidth / 2)) * 1.6, y: ((point.y - (rect.top + rect.height / 2)) / (innerHeight / 2)) * 1.6 }
        : null
      apply(step(state.current, { now, t: (now - t0) / 1000, k, target, base, reduced: reducedMotion() }), parts, eyes, blush, svg)
      raf = requestAnimationFrame(frame)
    }
    raf = requestAnimationFrame(frame)
    return () => {
      cancelAnimationFrame(raf)
      window.removeEventListener('pointermove', onPointer)
    }
  }, [])

  return (
    <div className={`flex flex-col items-start ${className}`}>
      {say != null && (
        <SpeechBubble tone={sayTone} compact={compact} tailLeft={size * 0.42} extra={sayExtra}>
          {say}
        </SpeechBubble>
      )}
      <div className="flex items-end gap-2">
        <div className="relative" style={{ width: size, height: size * 1.07 }}>
          <svg
            ref={svgRef}
            data-testid="coach-g"
            data-mood="idle"
            viewBox="0 0 200 215"
            width={size}
            height={size * 1.07}
            onClick={() => poke(state.current)}
            className="cursor-pointer overflow-visible select-none"
            role="img"
            aria-label={COACH_NAME}
          >
            <defs>
              <clipPath id={clip}>
                <circle cx="100" cy="100" r="80" />
              </clipPath>
            </defs>
            <ellipse data-g="shadow" cx="100" cy="200" rx="58" ry="9" fill="#000" opacity=".18" />
            <g data-g="body">
              <path data-g="t1" d="M168 76 C190 70 204 78 214 70 C208 86 192 88 170 88Z" fill={LIME} />
              <path data-g="t2" d="M166 84 C186 92 196 106 208 106 C198 116 182 106 164 94Z" fill={LIME} />
              <circle cx="100" cy="100" r="80" fill={GREEN} />
              <g clipPath={`url(#${clip})`}>
                <g data-g="band">
                  <rect x="10" y="58" width="180" height="18" rx="9" fill={LIME} />
                  <g data-g="logo" transform="translate(100 67)">
                    <path d="M-6 -7 L4 -7 L-1 0 L6 0 L-5 10 L-1 2 L-7 2Z" fill={GREEN} />
                  </g>
                </g>
              </g>
              <g data-g="face">
                {[0, 1].map((i) => (
                  <g key={i} data-g="eye" transform={`translate(${i ? 118 : 82} 122)`}>
                    <g data-g="open">
                      <rect data-g="pill" x="-8" y="-19" width="16" height="38" rx="8" fill="#fff" />
                    </g>
                    <path data-g="happy" d="M-12 5 Q0 -12 12 5" fill="none" stroke="#fff" strokeWidth="6" strokeLinecap="round" opacity="0" />
                    <path data-g="lid" d={i ? 'M-16 -24 L16 -24 L16 -14 L-16 -6Z' : 'M-16 -24 L16 -24 L16 -6 L-16 -14Z'} fill={GREEN} opacity="0" />
                  </g>
                ))}
                <ellipse data-g="blush" cx="66" cy="150" rx="10" ry="5" fill="#fda4af" opacity="0" />
                <ellipse data-g="blush" cx="134" cy="150" rx="10" ry="5" fill="#fda4af" opacity="0" />
              </g>
            </g>
          </svg>
          <div ref={sparkRef} aria-hidden className="pointer-events-none absolute top-[45%] left-1/2" />
        </div>
        {showName && <span className="pb-1 text-sm font-semibold tracking-wide opacity-80">{COACH_NAME}</span>}
      </div>
    </div>
  )
}

type Parts = Record<'body' | 'shadow' | 'face' | 'logo' | 'band' | 't1' | 't2', SVGElement>

/** 把一幀的姿勢寫進 SVG。 */
function apply(p: Pose, parts: Parts, eyes: SVGGElement[], blush: SVGElement[], svg: SVGSVGElement) {
  const { body: b } = p
  parts.body.setAttribute('transform', `translate(${b.x} ${b.y}) rotate(${b.rot} 100 110) translate(100 180) scale(${b.sx} ${b.sy}) translate(-100 -180)`)
  parts.shadow.setAttribute('rx', String(p.shadow.rx))
  parts.shadow.setAttribute('opacity', String(p.shadow.opacity))
  parts.face.setAttribute('transform', `translate(${p.face.x} ${p.face.y})`)
  parts.logo.setAttribute('transform', `translate(${p.logo.x} 67) scale(${p.logo.sx} 1)`)
  parts.band.setAttribute('transform', `translate(0 ${p.band.y})`)
  parts.t1.setAttribute('transform', `rotate(${p.tails[0]} 168 80)`)
  parts.t2.setAttribute('transform', `rotate(${p.tails[1]} 166 88)`)
  eyes.forEach((e, i) => {
    e.setAttribute('transform', `translate(${p.eyes.x[i]} 122) scale(${p.eyes.sx} ${p.eyes.sy})`)
    e.querySelector('[data-g="open"]')!.setAttribute('opacity', p.eyes.open ? '1' : '0')
    e.querySelector('[data-g="happy"]')!.setAttribute('opacity', p.eyes.happy ? '1' : '0')
    e.querySelector('[data-g="lid"]')!.setAttribute('opacity', p.eyes.lid ? '1' : '0')
    e.querySelector('[data-g="pill"]')!.setAttribute('transform', `translate(${p.eyes.pupil.x} ${p.eyes.pupil.y})`)
  })
  for (const el of blush) el.setAttribute('opacity', String(p.blush))
  svg.dataset.mood = p.mood
}

/** 做對的煙火：18 顆小點往外飛 0.9 秒（CSS 動畫，coach.css），結束就移除。 */
function burst(host: HTMLDivElement | null) {
  if (!host) return
  for (let i = 0; i < 18; i++) {
    const s = document.createElement('span')
    const a = Math.random() * Math.PI * 2
    const d = 60 + Math.random() * 60
    s.className = 'gc-g-spark'
    s.style.background = SPARK_COLORS[i % SPARK_COLORS.length]
    s.style.setProperty('--x', `${Math.cos(a) * d}px`)
    s.style.setProperty('--y', `${Math.sin(a) * d}px`)
    host.appendChild(s)
    setTimeout(() => s.remove(), 900)
  }
}
