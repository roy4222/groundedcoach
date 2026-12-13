/**
 * 教練一次只講一句（ROY-781）：左邊暫代頭像，右邊名字和一個對話泡泡。泡泡外框照這句的顏色：
 * ok 綠（做對）、fix 紅（要改）、unseen 灰（看不清楚）、info 藍（狀態、總結）。換句子時泡泡小小彈一下。
 * children 放在句子下面（例：「看完整總結」連結）。
 */
import type { ReactNode } from 'react'
import { CoachAvatar } from './CoachAvatar'
import './coach.css'

export type BubbleTone = 'ok' | 'fix' | 'unseen' | 'info'

/** 泡泡和小尾巴同一個實心底色（面板色再暗一點），尾巴才接得起來 */
const BG = 'bg-[color-mix(in_srgb,var(--gc-stage)_35%,var(--gc-panel))]'
const BORDER: Record<BubbleTone, string> = { ok: '#22c55e', fix: '#ef4444', unseen: 'var(--gc-unknown)', info: 'var(--gc-accent)' }

export function CoachBubble(props: { name: string; text: string; tone: BubbleTone; className?: string; children?: ReactNode; [data: `data-${string}`]: string | undefined }) {
  const { name, text, tone, className = '', children, ...data } = props
  return (
    <section {...data} aria-label={name} className={`flex items-start gap-3 ${className}`}>
      <CoachAvatar size={48} className="mt-5" />
      <div className="min-w-0 flex-1">
        <div className="mb-1 text-xs font-semibold tracking-wide opacity-70">{name}</div>
        <div
          key={text}
          role="status"
          aria-live="polite"
          data-tone={tone}
          className={`gc-bubble-in relative rounded-2xl border-2 px-4 py-3 ${BG}`}
          style={{ borderColor: BORDER[tone] }}
        >
          {/* 指向頭像的小尾巴 */}
          <span aria-hidden className={`absolute top-4 -left-[9px] size-4 rotate-45 border-b-2 border-l-2 ${BG}`} style={{ borderColor: BORDER[tone] }} />
          <p data-testid="coach-text" className="relative text-[19px] leading-snug font-semibold">
            {text}
          </p>
          {children}
        </div>
      </div>
    </section>
  )
}
