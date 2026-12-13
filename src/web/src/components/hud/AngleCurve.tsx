import { memo, useState } from 'react'
import { useStrings } from '@/lib/i18n'
import { CURVE_W as W, curveCache, type CurveGeometry, type CurvePoint } from './geometry'
import strings from './hud.strings'

/** 一下的時間範圍（秒），要改的那下用 fix 色。 */
export type CurveBand = { n: number; a: number; b: number; tone?: 'ok' | 'fix' }
const NO_BANDS: readonly CurveBand[] = []

/**
 * 角度曲線（SVG 自己畫）：路徑只在 points（陣列本身）、時間視窗 t0–t1、角度範圍或高度變時重算；
 * 播放頭 t 每幀動時只重畫那條直線（線和色帶在 memo 的子元件裡）。點一下呼叫 onSeek(秒)。
 */
export function AngleCurve({ points, bands = NO_BANDS, t, t0 = 0, t1, yMin = 0, yMax = 180, height = 130, onSeek }: {
  points: readonly CurvePoint[]
  bands?: readonly CurveBand[]
  t: number
  t0?: number
  t1: number
  yMin?: number
  yMax?: number
  height?: number
  onSeek?: (t: number) => void
}) {
  const s = useStrings(strings)
  const [cache] = useState(curveCache)
  const geom = cache(points, { t0, t1, yMin, yMax }, height)
  const x = ((Math.min(Math.max(t, t0), t1) - t0) / Math.max(1e-3, t1 - t0)) * W
  return (
    <svg
      role="img"
      aria-label={s.curve}
      viewBox={`0 0 ${W} ${height}`}
      preserveAspectRatio="none"
      className="block w-full cursor-pointer"
      style={{ height }}
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect()
        onSeek?.(t0 + ((e.clientX - r.left) / r.width) * (t1 - t0))
      }}
    >
      <CurveBody geom={geom} bands={bands} t0={t0} t1={t1} h={height} />
      <line x1={x} x2={x} y1={0} y2={height} className="stroke-current" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

const CurveBody = memo(function CurveBody({ geom, bands, t0, t1, h }: { geom: CurveGeometry; bands: readonly CurveBand[]; t0: number; t1: number; h: number }) {
  const x = (sec: number) => ((Math.min(Math.max(sec, t0), t1) - t0) / Math.max(1e-3, t1 - t0)) * W
  return (
    <>
      {bands.map((b) => (
        <rect key={b.n} x={x(b.a)} y={0} width={x(b.b) - x(b.a)} height={h} className={b.tone === 'fix' ? 'fill-(--gc-fix)/20' : 'fill-current/5'} />
      ))}
      <path d={geom.area} className="fill-(--gc-accent)/15" />
      <path d={geom.line} fill="none" className="stroke-(--gc-accent)" strokeWidth={2} vectorEffect="non-scaling-stroke" />
    </>
  )
})
