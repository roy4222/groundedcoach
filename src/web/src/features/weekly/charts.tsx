import { useId } from 'react'
import { fmt, trendIndexes, weekLabel, type Week } from './stats'

/**
 * 手寫 SVG 圖（資料只有 4–8 週，不裝圖表套件）。每個長條、每個點旁邊都標文字數值，
 * 兩組長條用實心與斜線分（不只靠顏色）。照原尺寸畫，容器比較窄時等比縮小（不放大）。
 */
const H = 200
const PAD = { top: 24, right: 12, bottom: 28, left: 12 }
const SLOT = 64

const width = (n: number) => Math.max(320, n * SLOT + PAD.left + PAD.right)
const slotX = (i: number) => PAD.left + i * SLOT + SLOT / 2
const plotH = H - PAD.top - PAD.bottom
const AXIS_CLS = 'fill-(--gc-muted) text-[11px]'
const VALUE_CLS = 'fill-(--gc-fg) text-[12px] font-semibold'

function XLabels({ weeks }: { weeks: Week[] }) {
  return weeks.map((w, i) => (
    <text key={w.week_start} x={slotX(i)} y={H - 8} textAnchor="middle" className={AXIS_CLS}>
      {weekLabel(w.week_start)}
    </text>
  ))
}

type BarLabels = { title: string; workouts: string; sets: string }

/** 每週兩根長條：訓練次數（實心）、組數（斜線）。高度以這幾週最多的組數為頂。 */
export function VolumeBars({ weeks, labels }: { weeks: Week[]; labels: BarLabels }) {
  // 合約保證 sets ≥ sessions；兩個都算進來，資料不合時長條也不會超出圖
  const top = Math.max(1, ...weeks.flatMap((w) => [w.sets, w.sessions]))
  const hatch = `gc-weekly-hatch-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const bw = 20
  const series = [
    { kind: 'sessions', value: (w: Week) => w.sessions, dx: -bw / 2 - 1, fill: 'var(--gc-accent)' },
    { kind: 'sets', value: (w: Week) => w.sets, dx: bw / 2 + 1, fill: `url(#${hatch})` },
  ] as const
  return (
    <figure className="flex flex-col gap-(--gc-space-2)">
      <svg
        role="img"
        aria-label={labels.title}
        data-testid="volume-chart"
        viewBox={`0 0 ${width(weeks.length)} ${H}`}
        width={width(weeks.length)}
        className="h-auto max-w-full"
      >
        <defs>
          <pattern id={hatch} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="var(--gc-surface)" />
            <rect width="3" height="6" fill="var(--gc-accent)" />
          </pattern>
        </defs>
        <line x1={PAD.left} x2={width(weeks.length) - PAD.right} y1={H - PAD.bottom} y2={H - PAD.bottom} stroke="var(--gc-border)" />
        {weeks.map((w, i) =>
          series.map((s) => {
            const v = s.value(w)
            const h = (v / top) * plotH
            const x = slotX(i) + s.dx - bw / 2
            return (
              <g key={`${w.week_start}-${s.kind}`} data-testid="bar" data-week={w.week_start} data-kind={s.kind} data-value={v}>
                <rect x={x} y={H - PAD.bottom - h} width={bw} height={h} fill={s.fill} stroke="var(--gc-accent)" />
                <text x={x + bw / 2} y={H - PAD.bottom - h - 4} textAnchor="middle" className={VALUE_CLS}>
                  {v}
                </text>
              </g>
            )
          }),
        )}
        <XLabels weeks={weeks} />
      </svg>
      <figcaption className="flex gap-(--gc-space-4) text-(length:--gc-text-sm)">
        <span className="inline-flex items-center gap-(--gc-space-1)">
          <svg aria-hidden width="14" height="14"><rect width="14" height="14" fill="var(--gc-accent)" /></svg>
          {labels.workouts}
        </span>
        <span className="inline-flex items-center gap-(--gc-space-1)">
          <svg aria-hidden width="14" height="14"><rect width="14" height="14" fill={`url(#${hatch})`} stroke="var(--gc-accent)" /></svg>
          {labels.sets}
        </span>
      </figcaption>
    </figure>
  )
}

type LineLabels = { title: string; sec: string; noValue: string }

/** 每週平均下放秒數：有值的點標秒數並連成線；沒有值的週標「—」；有值的不到兩週不畫線。 */
export function TempoLine({ weeks, labels }: { weeks: Week[]; labels: LineLabels }) {
  const values = weeks.map((w) => w.metrics.tempo_eccentric_sec)
  const top = Math.max(0.5, ...values.map((v) => v ?? 0)) * 1.15
  const y = (v: number) => H - PAD.bottom - (v / top) * plotH
  const line = trendIndexes(values)
  return (
    <svg
      role="img"
      aria-label={labels.title}
      data-testid="tempo-chart"
      viewBox={`0 0 ${width(weeks.length)} ${H}`}
      width={width(weeks.length)}
      className="h-auto max-w-full"
    >
      <line x1={PAD.left} x2={width(weeks.length) - PAD.right} y1={H - PAD.bottom} y2={H - PAD.bottom} stroke="var(--gc-border)" />
      {line.length > 0 && (
        <polyline
          data-testid="tempo-line"
          points={line.map((i) => `${slotX(i)},${y(values[i]!)}`).join(' ')}
          fill="none"
          stroke="var(--gc-accent)"
          strokeWidth={2}
        />
      )}
      {weeks.map((w, i) => {
        const v = values[i] ?? null
        const text = fmt(v)
        return (
          <g key={w.week_start} data-testid="tempo-point" data-week={w.week_start} data-value={v ?? ''}>
            {v !== null && <circle cx={slotX(i)} cy={y(v)} r={4} fill="var(--gc-accent)" />}
            <text x={slotX(i)} y={v === null ? H - PAD.bottom - 6 : y(v) - 8} textAnchor="middle" className={v === null ? AXIS_CLS : VALUE_CLS}>
              {text === null ? labels.noValue : labels.sec.replace('{v}', text)}
            </text>
          </g>
        )
      })}
      <XLabels weeks={weeks} />
    </svg>
  )
}
