/**
 * 教練的對話框（ROY-781）：同一時間只放一句。外框照這句的顏色：ok 綠（做對）、fix 紅（要改）、unseen 灰（看不清楚）、
 * info 藍（狀態、總結）。換句子時小小彈一下（coach.css）。
 * tail：down＝尾巴在下面、指著頭（Coach G 頭上冒出來的對話框）；tailLeft 是尾巴離左邊幾 px。
 */
import type { ReactNode } from 'react'
import './coach.css'

export type BubbleTone = 'ok' | 'fix' | 'unseen' | 'info'

/** 對話框和尾巴同一個實心底色（面板色再暗一點），尾巴才接得起來 */
const BG = 'bg-[color-mix(in_srgb,var(--gc-stage)_35%,var(--gc-panel))]'
export const TONE_COLOR: Record<BubbleTone, string> = { ok: '#22c55e', fix: '#ef4444', unseen: 'var(--gc-unknown)', info: 'var(--gc-accent)' }

export function SpeechBubble(props: { tone: BubbleTone; children: ReactNode; extra?: ReactNode; compact?: boolean; tail?: 'down' | 'none'; tailLeft?: number }) {
  const { tone, children, extra, compact = false, tail = 'down', tailLeft = 32 } = props
  return (
    <div
      role="status"
      aria-live="polite"
      data-tone={tone}
      className={`gc-bubble-in relative w-full rounded-2xl border-2 ${compact ? 'px-3 py-2' : 'px-4 py-3'} ${BG} ${tail === 'down' ? 'mb-3' : ''}`}
      style={{ borderColor: TONE_COLOR[tone] }}
    >
      {tail === 'down' && (
        <span aria-hidden className={`absolute -bottom-[9px] size-4 rotate-45 border-r-2 border-b-2 ${BG}`} style={{ borderColor: TONE_COLOR[tone], left: tailLeft }} />
      )}
      <div data-testid="coach-text" className={`relative font-semibold ${compact ? 'text-[15px] leading-snug' : 'text-[19px] leading-snug'}`}>
        {children}
      </div>
      {extra}
    </div>
  )
}
