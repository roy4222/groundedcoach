import { useEffect, useMemo } from 'react'
import { SectionTitle } from '@/components/hud/blocks'
import { focusFor } from '@/lib/coach/joints'
import { cueText, pickPoints, type Point } from '@/lib/coach/summary'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import { FocusFrame, TONE_COLOR } from '../FocusFrame'
import { frameAt } from '../frames'
import { createKeyframeLoader, keyframeFor, type KeyframeLoader } from '../keyframes'
import type { Session, Series } from '../useAnalysisData'
import type { PanelDef, PanelProps } from './index'
import strings from './summary.strings'
import { fill } from './top.strings'

type Keyframe = Session['keyframes'][number]
type T = Record<keyof typeof strings.en, string>

function PointCard({
  point,
  exercise,
  keyframes,
  series,
  loader,
  lang,
  t,
  onSelect,
}: {
  point: Point
  exercise: string
  keyframes: readonly Keyframe[]
  series: Series | null
  loader: KeyframeLoader
  lang: Lang
  t: T
  onSelect: (n: number) => void
}) {
  const focus = focusFor(exercise, point.rule)
  const k = keyframeFor(keyframes, point.check, focus?.role ?? 'mid')
  const frame = k && series ? frameAt(series, k.t_sec) : null
  const text = cueText(exercise, point.rule, point.kind, lang)
  const n = point.reps.length
  const all = point.kind === 'good' ? t.goodAll : t.fixAll
  const some = point.kind === 'good' ? t.goodSome : t.fixSome
  const count = n === point.total ? fill(all, { n }) : fill(some, { n, total: point.total })
  return (
    <li
      data-point={point.kind}
      data-rule={point.rule}
      className="flex min-w-0 flex-col overflow-hidden rounded-lg border bg-(--gc-stage)/25"
      style={{ borderColor: `${TONE_COLOR[point.kind]}99` }}
    >
      {k && (
        <button type="button" className="block" onClick={() => onSelect(point.check.rep)} aria-label={fill(t.pointRep, { n: point.check.rep })}>
          <FocusFrame loader={loader} keyframe={k} frame={frame} focus={focus} tone={point.kind} alt={text} />
        </button>
      )}
      <div className="flex flex-col gap-0.5 p-2.5">
        <p data-cue className="text-[15px] leading-snug font-semibold">
          {text}
        </p>
        <p className="text-xs opacity-60">
          {count}
          {k && ` · ${fill(t.pointRep, { n: point.check.rep })}`}
        </p>
      </div>
    </li>
  )
}

/**
 * 做得好 1–2 點、要改 1–2 點（ROY-782）：每點一張關鍵幀，疊那一下的骨架，相關的關節圈起來（做得好綠、要改紅），旁邊一句教練的話。
 * 點選哪幾條跟總結那一段同一套（lib/coach/summary.ts 的 pickPoints：要改的含新手模式藏起來的）。點圖跳到那一下。
 */
function Points({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { report, session, series, sessionId, playhead } = ctx
  const points = useMemo(() => (report ? pickPoints(report) : null), [report])
  const loader = useMemo(() => createKeyframeLoader(sessionId), [sessionId])
  useEffect(() => () => loader.dispose(), [loader])
  if (!report || !points) return null
  const groups = [
    { kind: 'good' as const, title: t.goodTitle, list: points.good },
    { kind: 'fix' as const, title: t.fixTitle, list: points.fix },
  ].filter((g) => g.list.length > 0)
  return (
    <div data-testid="points">
      {groups.map((g) => (
        <section key={g.kind} data-points={g.kind}>
          <SectionTitle>
            <span className="inline-flex items-center gap-2">
              <span aria-hidden className="size-2.5 rounded-full" style={{ background: TONE_COLOR[g.kind] }} />
              {g.title}
            </span>
          </SectionTitle>
          <ul className="grid grid-cols-2 gap-2.5">
            {g.list.map((p) => (
              <PointCard
                key={p.rule}
                point={p}
                exercise={report.exercise}
                keyframes={session.keyframes}
                series={series}
                loader={loader}
                lang={lang}
                t={t}
                onSelect={playhead.selectRep}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

export default { id: 'points', order: 20, when: (ctx) => ctx.report !== null, Component: Points } satisfies PanelDef
