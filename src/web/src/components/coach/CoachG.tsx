/**
 * Coach G（ROY-781，12/13 Boss 定案）：即時頁的教練，之後報告頁也會用。外型和動作從 gc-coach 的 coach-avatar-B-v3 原型移植：
 * 平面的深綠圓球（#0f766e）、萊姆綠頭帶（#a3e635）加深綠閃電、右邊兩條綁帶尾巴、白色膠囊眼睛；不用漸層、不做 3D 光影。
 *
 * 動作（一個 requestAnimationFrame 迴圈直接改 SVG 屬性，不經過 React 重畫）：
 * - 待機：上下浮動、輕晃、隨機眨眼，偶爾連眨兩下。
 * - lookAt 給點（畫面座標 px，或每幀呼叫的函式）：眼睛跟著那個點轉；沒有點就自己東張西望。
 * - 點一下：嚇一跳，眼睛放大。
 * - reaction 換成新的 id：good＝跳起來、彎月眼、臉紅、冒煙火；bad＝搖頭、皺眉。
 * - mood 'sleepy'：半瞇眼（休息倒數時）。
 * - 系統設定 prefers-reduced-motion：不浮動、不跳、不搖，只留表情和眼神。
 * say 有東西時，對話框從頭上冒出來（SpeechBubble，尾巴朝下指著他）。
 */
import { useEffect, useId, useRef, type ReactNode } from 'react'
import { SpeechBubble, type BubbleTone } from './CoachBubble'
import './coach.css'

export const COACH_NAME = 'Coach G'

/** 畫面座標（px，和 clientX／clientY 同一套） */
export type LookAt = { x: number; y: number }
export type CoachGReaction = { kind: 'good' | 'bad'; id: number }
export type CoachGMood = 'idle' | 'sleepy'

export type CoachGProps = {
  /** 圓球的寬（px），預設 96 */
  size?: number
  mood?: CoachGMood
  /** 一次性的反應：id 換了就再做一次 */
  reaction?: CoachGReaction | null
  /** 眼睛看哪裡：固定的點，或每幀呼叫一次的函式（回 null＝東張西望） */
  lookAt?: LookAt | null | (() => LookAt | null)
  /** 對話框的內容；沒有就不顯示對話框 */
  say?: ReactNode
  sayTone?: BubbleTone
  /** 對話框裡的額外內容（例：連結），放在句子下面 */
  sayExtra?: ReactNode
  /** 對話框的字級：大（面板）或小（手機浮在影片上） */
  compact?: boolean
  /** 顯示名字 */
  showName?: boolean
  className?: string
}

const GREEN = '#0f766e'
const LIME = '#a3e635'
const SPARK_COLORS = ['#22c55e', '#a3e635', '#facc15', '#38bdf8']

type Mood = 'idle' | 'sleepy' | 'happy' | 'stern'

export function CoachG({ size = 96, mood = 'idle', reaction = null, lookAt = null, say, sayTone = 'info', sayExtra, compact = false, showName = true, className = '' }: CoachGProps) {
  const svgRef = useRef<SVGSVGElement>(null)
  const sparkRef = useRef<HTMLDivElement>(null)
  const props = useRef({ mood, lookAt })
  useEffect(() => {
    props.current = { mood, lookAt }
  }, [mood, lookAt])
  const clip = `coach-g-ball-${useId().replace(/:/g, '')}`
  const st = useRef({ gx: 0, gy: 0, tx: 0, ty: 0, blink: 0, nextBlink: 1500, nextLook: 0, hop: 0, shake: 0, surp: 0, mood: 'idle' as Mood, moodUntil: 0 })

  // 反應：做對跳起來＋煙火，做錯搖頭皺眉
  useEffect(() => {
    if (!reaction) return
    const s = st.current
    const now = performance.now()
    if (reaction.kind === 'good') {
      s.mood = 'happy'
      s.moodUntil = now + 1300
      s.hop = 1
      burst(sparkRef.current)
    } else {
      s.mood = 'stern'
      s.moodUntil = now + 1500
      s.shake = 1
    }
  }, [reaction])

  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    const q = <T extends SVGElement>(sel: string) => svg.querySelector<T>(sel)!
    const body = q('[data-g="body"]')
    const shadow = q('[data-g="shadow"]')
    const face = q('[data-g="face"]')
    const logo = q('[data-g="logo"]')
    const band = q('[data-g="band"]')
    const t1 = q('[data-g="t1"]')
    const t2 = q('[data-g="t2"]')
    const eyes = [...svg.querySelectorAll<SVGGElement>('[data-g="eye"]')]
    const blush = [...svg.querySelectorAll<SVGElement>('[data-g="blush"]')]
    const reduce = matchMedia('(prefers-reduced-motion: reduce)')
    const s = st.current
    const t0 = performance.now()
    let last = t0
    let rect = svg.getBoundingClientRect()
    let rectAt = t0
    let raf = 0

    const frame = (now: number) => {
      const k = Math.min(3, (now - last) / 16.7) // 照 60 fps 的步幅衰減，掉幀也一樣快
      last = now
      const t = (now - t0) / 1000
      const still = reduce.matches
      if (now - rectAt > 500) {
        rect = svg.getBoundingClientRect()
        rectAt = now
      }
      // 眼神：有點就看著它，沒有就每 0.7–2.9 秒換個地方看
      const p = typeof props.current.lookAt === 'function' ? props.current.lookAt() : props.current.lookAt
      if (p) {
        const cx = rect.left + rect.width / 2
        const cy = rect.top + rect.height / 2
        s.tx = clamp(((p.x - cx) / (innerWidth / 2)) * 1.6)
        s.ty = clamp(((p.y - cy) / (innerHeight / 2)) * 1.6)
      } else if (now > s.nextLook) {
        const r = Math.random()
        s.tx = r < 0.25 ? 0 : Math.random() * 2 - 1
        s.ty = r < 0.25 ? 0 : Math.random() * 1.4 - 0.7
        s.nextLook = now + 700 + Math.random() * 2200
      }
      // 眨眼：2.2–5.2 秒一次，兩成機會馬上再眨一次
      if (now > s.nextBlink) {
        s.blink = 1
        s.nextBlink = now + (Math.random() < 0.2 ? 220 : 2200 + Math.random() * 3000)
      }
      // 做對、做錯的表情過了時間就回到平常的 mood（待機或半瞇眼）
      if (now > s.moodUntil) s.mood = props.current.mood
      const ease = p ? 0.18 : 0.07
      s.gx += (s.tx - s.gx) * Math.min(1, ease * k)
      s.gy += (s.ty - s.gy) * Math.min(1, ease * k)
      s.blink = Math.max(0, s.blink - 0.12 * k)
      s.surp = Math.max(0, s.surp - 0.02 * k)
      s.hop = Math.max(0, s.hop - 0.025 * k)
      s.shake = Math.max(0, s.shake - 0.03 * k)

      const bob = still ? 0 : Math.sin(t * 2) * 4
      const hopY = still ? 0 : -Math.sin(s.hop * Math.PI) * 30
      const wob = still ? 0 : Math.sin(s.shake * 30) * s.shake
      const rot = wob * 6 + s.gx * 4 + (still ? 0 : Math.sin(t * 1.3) * 1.5)
      const sq = !still && s.hop > 0 ? 1 + Math.sin(s.hop * Math.PI * 2) * 0.06 : 1
      body.setAttribute('transform', `translate(${wob * 10} ${bob + hopY}) rotate(${rot} 100 110) translate(100 180) scale(${sq} ${2 - sq}) translate(-100 -180)`)
      const lift = bob + hopY
      shadow.setAttribute('rx', String(58 + lift * 0.6))
      shadow.setAttribute('opacity', String(0.18 + lift * 0.002))
      face.setAttribute('transform', `translate(${s.gx * 20} ${s.gy * 10})`)
      logo.setAttribute('transform', `translate(${100 + s.gx * 30} 67) scale(${Math.cos(s.gx * 1.1)} 1)`)
      band.setAttribute('transform', `translate(0 ${s.gy * 5})`)
      t1.setAttribute('transform', `rotate(${(still ? 0 : Math.sin(t * 5) * 8) - s.gx * 10} 168 80)`)
      t2.setAttribute('transform', `rotate(${(still ? 0 : Math.sin(t * 5 + 1.3) * 10) - s.gx * 10} 166 88)`)
      const open = s.mood === 'sleepy' ? 0.35 : 1
      const surp = 1 + s.surp * 0.3
      const blinkS = 1 - Math.sin(Math.min(1, s.blink) * Math.PI) * 0.95
      eyes.forEach((e, i) => {
        const cx = i ? 118 : 82
        e.setAttribute('transform', `translate(${cx + s.gx * (i ? 2 : -2)} 122) scale(${surp} ${Math.max(0.06, blinkS * open * surp)})`)
        e.querySelector('[data-g="open"]')!.setAttribute('opacity', s.mood === 'happy' ? '0' : '1')
        e.querySelector('[data-g="happy"]')!.setAttribute('opacity', s.mood === 'happy' ? '1' : '0')
        e.querySelector('[data-g="lid"]')!.setAttribute('opacity', s.mood === 'stern' ? '1' : '0')
        e.querySelector('[data-g="pill"]')!.setAttribute('transform', `translate(${s.gx * 6} ${(s.gy * 9 + (s.mood === 'sleepy' ? 6 : 0)) * 0.6})`)
      })
      for (const b of blush) b.setAttribute('opacity', s.mood === 'happy' ? '0.7' : '0')
      svg.dataset.mood = s.mood
      raf = requestAnimationFrame(frame)
    }
    raf = requestAnimationFrame(frame)
    return () => cancelAnimationFrame(raf)
  }, [])

  const onClick = () => {
    st.current.surp = 1
  }

  return (
    <div className={`flex flex-col items-start ${className}`}>
      {say != null && (
        <SpeechBubble tone={sayTone} compact={compact} tail="down" tailLeft={size * 0.42} extra={sayExtra}>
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
            onClick={onClick}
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
                  <g data-g="logo">
                    <path d="M-6 -7 L4 -7 L-1 0 L6 0 L-5 10 L-1 2 L-7 2Z" fill={GREEN} />
                  </g>
                </g>
              </g>
              <g data-g="face">
                {[0, 1].map((i) => (
                  <g key={i} data-g="eye">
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

const clamp = (v: number) => Math.max(-1, Math.min(1, v))

/** 做對的煙火：18 顆小點往外飛 0.9 秒（CSS 動畫，coach.css），結束就移除。 */
function burst(host: HTMLDivElement | null) {
  if (!host || matchMedia('(prefers-reduced-motion: reduce)').matches) return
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
