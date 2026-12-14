/**
 * 畫面中央跳出的次數（ROY-781）：每結算一下彈出大大的 1、2、3，約 0.8 秒後淡出。
 * 綠＝判得出的規則都通過（加一圈光圈和煙火）、紅＝至少一條要改、灰＝每條都看不到。
 * 第 3a 階段（每一下問決策模型）：次數照樣在規則結算時馬上跳，但先用中性的白色、停住不淡出（data-tone="pending"）；
 * 模型的結果回來（最多 1.5 秒）才換成綠、紅、灰（綠的這時才放煙火），停一下再淡出。沒問模型的那一下和以前一樣直接上色。
 * ROY-793（#127 審查 P2-5）：
 * - 問模型的那一下，數字放在深色圓底（外圈白邊）上：白底的範例片（Kimmerle）上白色數字以前幾乎看不到，深色的鏡頭畫面也分得出來。
 *   結果回來換色時圓底照留，一起淡出。
 * - 沒問模型的那一下（這組遇過 404、第 31 下以後）就算卡在還在等的前一下後面，也從一開始就是最終的顏色和動畫（event.tone），
 *   不會先中性、前一下回來才換 class 讓動畫從頭再彈一次。
 * - data-settled-at：規則結算的時間（performance.now），e2e 用來確認顏色真的等滿了等待時間。
 * - data-judged-at、data-judge-source（ROY-796）：這一下定案、顏色換上去的時間（performance.now）和依據（model｜rule-timeout｜rule-only），
 *   正式建置也有（主腦在正式建置上量延遲用）；每下小卡上也有同樣的屬性。
 * 只用 CSS 動畫（live.css），不加套件、不用 canvas，不拖慢骨架推論。
 * 量延遲：掛上去（React 提交）和之後的下一個畫面（requestAnimationFrame）各記一次時間，減掉規則結算的時間，寫進 data-latency-ms 和 recordLatency。
 * 每一下只量一次（掛上去那次）：之後變色不算。
 */
import { useLayoutEffect, useRef } from 'react'
import { NUM } from '@/components/hud/blocks'
import type { RepTone } from '@/lib/coach/live'
import './live.css'
import { recordLatency, type RepEvent } from './useRepFeed'

type PopTone = RepTone | 'pending'
const COLOR: Record<PopTone, string> = { ok: '#22c55e', fix: '#ef4444', unseen: 'var(--gc-unknown)', pending: '#f8fafc' }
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
  // 每一下用新的 key：重新掛上去，動畫從頭播（等模型的那一下變色時不重掛，次數不會跳兩次）
  return <Pop key={`${event.n}-${event.settledAt}`} event={event} />
}

function Pop({ event }: { event: RepEvent }) {
  const ref = useRef<HTMLDivElement>(null)
  const { n, say, waited, settledAt, repEndToSettleSec } = event
  const tone: PopTone = event.tone ?? 'pending'
  const firstTone = useRef(tone)
  useLayoutEffect(() => {
    // 掛進畫面（React 提交）的時間：之後瀏覽器下一個畫面就畫出來
    const commitMs = performance.now() - settledAt
    const id = requestAnimationFrame(() => {
      const ms = performance.now() - settledAt
      ref.current?.setAttribute('data-latency-ms', ms.toFixed(1))
      recordLatency({ n, tone: firstTone.current, settleToCommitMs: commitMs, settleToPaintMs: ms, repEndToSettleSec })
    })
    return () => cancelAnimationFrame(id)
  }, [n, settledAt, repEndToSettleSec])

  const color = COLOR[tone]
  // 沒問模型：彈出、停、淡出（gc-rep-pop），一開始就是最終的顏色；等模型中：彈出後停住（-wait）；結果回來：換色、停一下再淡出（-done）
  const anim = !waited ? 'gc-rep-pop' : event.tone ? 'gc-rep-pop-done' : 'gc-rep-pop-wait'
  return (
    <div
      ref={ref}
      data-testid="live-rep-pop"
      data-rep={n}
      data-tone={tone}
      data-settled-at={settledAt.toFixed(1)}
      data-judged-at={event.judgedAt?.toFixed(1)}
      data-judge-source={event.source ?? undefined}
      aria-hidden
      className="pointer-events-none absolute inset-0 z-[7] grid place-items-center overflow-hidden"
    >
      <div className="relative grid place-items-center">
        {tone === 'ok' && (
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
        <div className={`${anim} flex flex-col items-center`}>
          <span
            className={`${NUM} text-[clamp(96px,16vw,200px)] ${waited ? 'gc-rep-plate' : ''}`}
            style={{ color, textShadow: waited ? undefined : '0 4px 24px rgb(0 0 0 / 0.55)' }}
          >
            {n}
          </span>
          {say?.praise && (
            <span className={`${NUM} mt-1 text-[clamp(22px,3vw,34px)] tracking-[0.2em] uppercase`} style={{ color, textShadow: '0 2px 12px rgb(0 0 0 / 0.6)' }}>
              {say.praise}
            </span>
          )}
        </div>
      </div>
    </div>
  )
}
