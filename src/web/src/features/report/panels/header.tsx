import { TriangleAlert } from 'lucide-react'
import { useLang, useStrings } from '@/lib/i18n'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

/** 動作名稱、視角、第幾下／共幾下；取景不合格時在這裡提醒（用 hint_code 對字串，不顯示後端原文）。 */
function Header({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { session, exerciseName, playhead } = ctx
  const total = session.reps.length
  const framing = session.framing
  const hintKey = framing?.hint_code ? `hint_${framing.hint_code}` : null
  const hint = hintKey && hintKey in t ? t[hintKey as keyof typeof t] : t.hint_generic
  return (
    <header className="flex flex-col gap-(--gc-space-1)">
      <h1 className="text-(length:--gc-text-xl) leading-tight font-bold">{exerciseName?.[lang] ?? session.exercise}</h1>
      <p className="flex flex-wrap items-baseline gap-x-(--gc-space-3) text-(length:--gc-text-sm) text-(--gc-muted)">
        <span data-testid="rep-position" className="text-(length:--gc-text-base) font-semibold text-(--gc-fg) tabular-nums">
          {playhead.rep === null ? fill(t.repNone, { total }) : fill(t.repPosition, { n: playhead.rep, total })}
        </span>
        <span>{fill(t.counted, { n: session.summary.reps_counted })}</span>
        <span>
          {t.view}: {t[`view_${session.summary.dominant_view}`]}
        </span>
      </p>
      {framing && !framing.ok && (
        <p
          data-testid="framing-hint"
          className="mt-(--gc-space-1) flex items-start gap-(--gc-space-2) rounded-(--gc-radius) bg-(--gc-status-fix-bg) p-(--gc-space-2) text-(length:--gc-text-sm) text-(--gc-status-fix)"
        >
          <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          {hint}
        </p>
      )}
    </header>
  )
}

export default { id: 'header', order: 10, Component: Header } satisfies PanelDef
