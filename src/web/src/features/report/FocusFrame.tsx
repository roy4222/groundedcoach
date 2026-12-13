import { useEffect, useState } from 'react'
import { sided, type Focus } from '@/lib/coach/joints'
import { cropBox, jointVisible, type OverlayFrame } from './frames'
import type { KeyframeLoader } from './keyframes'
import { EDGES } from './layers/skeleton'
import type { AnalysisData } from './useAnalysisData'

type Keyframe = AnalysisData['session']['keyframes'][number]
export type Tone = 'good' | 'fix'
type Pt = { x: number; y: number }

/** 做得好用綠、要改用紅（Boss 12/13：紅圈或紅線標出來，做得好用綠色）。 */
export const TONE_COLOR: Record<Tone, string> = { good: '#22c55e', fix: '#ef4444' }

const inside = (p: readonly number[]) => p[0]! >= 0 && p[0]! <= 1 && p[1]! >= 0 && p[1]! <= 1

/**
 * 一張關鍵幀，上面疊那一刻的骨架，把這條規則在看的關節圈起來、骨段描粗（lib/coach/joints.ts）。
 * - 圖照現有的載法（keyframes.ts：有示範碼時帶標頭取圖）；取不到時是黑底，骨架照畫。
 * - 骨架點是 0–1 的相對座標，乘上關鍵幀的 w、h 就是圖上的位置；圖和骨架畫在同一個 SVG 裡，裁成正方形時一起裁（cropBox）。
 * - 看不到的點（信心低、在畫面外）不畫、不圈；focus 是 null（對照表沒有這條規則）時只畫骨架。
 */
export function FocusFrame({
  loader,
  keyframe: k,
  frame,
  focus,
  tone,
  alt,
}: {
  loader: KeyframeLoader
  keyframe: Keyframe
  frame: OverlayFrame | null
  focus: Focus | null
  tone: Tone
  alt: string
}) {
  const [got, setGot] = useState<{ id: string; src: string | null }>({ id: '', src: null })
  useEffect(() => {
    let alive = true
    loader.load(k.id).then(
      (src) => alive && setGot({ id: k.id, src }),
      () => alive && setGot({ id: k.id, src: null }),
    )
    return () => {
      alive = false
    }
  }, [loader, k.id])
  const mine = got.id === k.id
  const src = mine ? got.src : null
  const W = k.w
  const H = k.h
  const color = TONE_COLOR[tone]

  const pts: (Pt | null)[] = frame ? frame.kp.map((p, i) => (jointVisible(frame, i) && inside(p) ? { x: p[1] * W, y: p[0] * H } : null)) : []
  const box = cropBox(pts, W, H)
  const u = box.w / 100
  const names: readonly string[] = frame?.keypoint_names ?? []
  const at = (name: string) => {
    const i = names.indexOf(name)
    return i >= 0 ? (pts[i] ?? null) : null
  }
  const joints = focus ? focus.joints.flatMap(sided).flatMap((n) => (at(n) ? [{ name: n, ...at(n)! }] : [])) : []
  const bones = focus
    ? focus.bones.flatMap(([a, b]) =>
        (['left', 'right'] as const).flatMap((side) => {
          const p = at(`${side}_${a}`)
          const q = at(`${side}_${b}`)
          return p && q ? [{ key: `${side}_${a}-${b}`, p, q }] : []
        }),
      )
    : []

  return (
    <div
      data-testid="focus-frame"
      data-tone={tone}
      data-state={!mine ? 'loading' : src ? 'ready' : 'error'}
      data-highlight={joints.map((j) => j.name).join(' ')}
      role="img"
      aria-label={alt}
      className="relative aspect-square w-full overflow-hidden rounded-md bg-black"
    >
      <svg viewBox={`${box.x} ${box.y} ${box.w} ${box.h}`} className="absolute inset-0 size-full" aria-hidden>
        {src && <image href={src} x={0} y={0} width={W} height={H} preserveAspectRatio="none" />}
        <g strokeLinecap="round">
          {EDGES.map(([a, b]) => {
            const p = pts[a]
            const q = pts[b]
            if (!p || !q) return null
            return (
              <g key={`${a}-${b}`}>
                <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke="rgba(0,0,0,0.5)" strokeWidth={1.8 * u} />
                <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke="rgba(255,255,255,0.85)" strokeWidth={0.8 * u} />
              </g>
            )
          })}
          {bones.map(({ key, p, q }) => (
            <g key={key} data-bone={key}>
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke="rgba(0,0,0,0.55)" strokeWidth={3.8 * u} />
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke={color} strokeWidth={2.4 * u} />
            </g>
          ))}
        </g>
        {pts.map((p, i) => p && <circle key={i} cx={p.x} cy={p.y} r={1 * u} fill="#fff" />)}
        {joints.map((j) => (
          <g key={j.name} data-joint={j.name}>
            <circle cx={j.x} cy={j.y} r={5.5 * u} fill={color} fillOpacity={0.2} stroke="rgba(0,0,0,0.55)" strokeWidth={2 * u} />
            <circle cx={j.x} cy={j.y} r={5.5 * u} fill="none" stroke={color} strokeWidth={1.1 * u} />
            <circle cx={j.x} cy={j.y} r={1.5 * u} fill={color} />
          </g>
        ))}
      </svg>
    </div>
  )
}
