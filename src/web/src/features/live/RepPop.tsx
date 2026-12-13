/**
 * 畫面中央跳出的次數（ROY-781）：每結算一下彈出大大的 1、2、3，約 0.8 秒後淡出。
 * 綠＝判得出的規則都通過（加一圈光圈和煙火）、紅＝至少一條要改、灰＝每條都看不到。
 * 只用 CSS 動畫（live.css），不加套件、不用 canvas，不拖慢骨架推論。
 * 量延遲：掛上去（React 提交）和之後的下一個畫面（requestAnimationFrame）各記一次時間，減掉規則結算的時間，寫進 data-latency-ms 和 recordLatency。
 */
import { useLayoutEffect, useRef } from 'react'
import { NUM } from '@/components/hud/blocks'
import type { RepTone } from '@/lib/coach/live'
import './live.css'
import { recordLatency, type RepEvent } from './useRepFeed'

const COLOR: Record<RepTone, string> = { ok: '#22c55e', fix: '#ef4444', unseen: 'var(--gc-unknown)' }
const SPARK_COLORS = ['#22c55e', '#a3e635', '#facc15', '#38bdf8']
const SPARKS = 16

/** 煙火的方向：16 顆平均分在一圈上，距離交錯（固定的，不用亂數，每次都一樣）。 */
const sparks = Array.from({ length: SPARKS }, (_, i) => {
  const a = (i / SPARKS) * Math.PI * 2
  const d = i % 2 ? 150 : 115
  return { dx: `${Math.round(Math.cos(a) * d)}px`, dy: `${Math.round(Math.sin(a) * d)}px`, color: SPARK_COLORS[i % SPARK_COLORS.length] }
})

export function RepPop({ event }: { event: RepEvent | null }) {
  if (!event) return null
  // 每一下用新的 key：重新掛上去，動畫從頭播
  return <Pop key={`${event.say.n}-${event.settledAt}`} event={event} />
}

function Pop({ event }: { event: RepEvent }) {
  const ref = useRef<HTMLDivElement>(null)
  const { say, settledAt, repEndToSettleSec } = event
  useLayoutEffect(() => {
    // 掛進畫面（React 提交）的時間：之後瀏覽器下一個畫面就畫出來
    const commitMs = performance.now() - settledAt
    const id = requestAnimationFrame(() => {
      const ms = performance.now() - settledAt
      ref.current?.setAttribute('data-latency-ms', ms.toFixed(1))
      recordLatency({ n: say.n, tone: say.tone, settleToCommitMs: commitMs, settleToPaintMs: ms, repEndToSettleSec })
    })
    return () => cancelAnimationFrame(id)
  }, [say.n, say.tone, settledAt, repEndToSettleSec])

  const color = COLOR[say.tone]
  return (
    <div
      ref={ref}
      data-testid="live-rep-pop"
      data-rep={say.n}
      data-tone={say.tone}
      aria-hidden
      className="pointer-events-none absolute inset-0 z-[7] grid place-items-center overflow-hidden"
    >
      <div className="relative grid place-items-center">
        {say.tone === 'ok' && (
          <>
            <span className="gc-rep-ring absolute top-1/2 left-1/2 size-[clamp(140px,22vw,260px)] rounded-full border-[6px]" style={{ borderColor: color }} />
            {sparks.map((s, i) => (
              <span
                key={i}
                className="gc-rep-spark absolute top-1/2 left-1/2 size-2.5 rounded-full"
                style={{ background: s.color, ['--dx' as string]: s.dx, ['--dy' as string]: s.dy, animationDelay: `${(i % 4) * 25}ms` }}
              />
            ))}
          </>
        )}
        <div className="gc-rep-pop flex flex-col items-center">
          <span className={`${NUM} text-[clamp(96px,16vw,200px)]`} style={{ color, textShadow: '0 4px 24px rgb(0 0 0 / 0.55)' }}>
            {say.n}
          </span>
          {say.praise && (
            <span className={`${NUM} mt-1 text-[clamp(22px,3vw,34px)] tracking-[0.2em] uppercase`} style={{ color, textShadow: '0 2px 12px rgb(0 0 0 / 0.6)' }}>
              {say.praise}
            </span>
          )}
        </div>
      </div>
    </div>
  )
}
