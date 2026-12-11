import { CircleCheck, CircleDashed, CircleMinus, CircleQuestionMark, CircleSlash, TriangleAlert } from 'lucide-react'
import { useStrings } from '@/lib/i18n'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

type ChipStatus = 'ok' | 'fix' | 'undecidable' | 'rejected' | 'pending' | 'unavailable'

const STYLE: Record<ChipStatus, { Icon: typeof CircleCheck; cls: string }> = {
  ok: { Icon: CircleCheck, cls: 'text-(--gc-status-ok) bg-(--gc-status-ok-bg)' },
  fix: { Icon: TriangleAlert, cls: 'text-(--gc-status-fix) bg-(--gc-status-fix-bg)' },
  undecidable: { Icon: CircleQuestionMark, cls: 'text-(--gc-status-unknown) bg-(--gc-status-unknown-bg)' },
  rejected: { Icon: CircleSlash, cls: 'text-(--gc-muted) bg-(--gc-bg) border-dashed' },
  pending: { Icon: CircleDashed, cls: 'text-(--gc-muted) bg-(--gc-bg)' },
  unavailable: { Icon: CircleMinus, cls: 'text-(--gc-muted) bg-(--gc-bg)' },
}
const CELL = { ok: 'bg-(--gc-status-ok)', fix: 'bg-(--gc-status-fix)', undecidable: 'bg-(--gc-status-unknown-bg) border border-(--gc-status-unknown)' }

/** 每一下一塊：狀態讀報告的 reps[]（沒問題／要改幾項／無法判斷）；沒計入的標原因；報告還沒到是中性色。點了跳到那一下。 */
function RepChips({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const { session, report, reportState, playhead } = ctx
  const byRep = new Map(report?.reps.map((r) => [r.rep, r]))
  return (
    <div className="flex flex-col gap-(--gc-space-2)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">{t.reps}</h2>
      <ul className="flex flex-wrap gap-(--gc-space-2)">
        {session.reps.map((r) => {
          const checks = byRep.get(r.rep)
          const status: ChipStatus = !r.counted
            ? 'rejected'
            : checks
              ? checks.status
              : reportState === 'error'
                ? 'unavailable'
                : 'pending'
          const { Icon, cls } = STYLE[status]
          const reasonKey = `reject_${r.reject_reason}`
          const label =
            status === 'fix' ? fill(t.chip_fix, { n: checks?.n_issues ?? 0 }) : t[`chip_${status}`]
          return (
            <li key={r.rep} className="min-w-0">
              <button
                type="button"
                data-rep-chip={r.rep}
                data-status={status}
                aria-pressed={playhead.rep === r.rep}
                onClick={() => playhead.selectRep(r.rep)}
                className={`flex min-h-(--gc-tap) flex-col items-start gap-(--gc-space-1) rounded-(--gc-radius) border px-(--gc-space-2) py-(--gc-space-1) text-left text-(length:--gc-text-xs) ${cls} ${playhead.rep === r.rep ? 'border-2 border-(--gc-fg)' : 'border-(--gc-border)'}`}
              >
                <span className="flex items-center gap-(--gc-space-1) font-semibold">
                  <Icon aria-hidden className="size-4 shrink-0" />#{r.rep} {label}
                </span>
                {!r.counted && (
                  <span data-reject-reason={r.reject_reason ?? ''} className="text-(--gc-fg)">
                    {reasonKey in t ? t[reasonKey as keyof typeof t] : t.reject_generic}
                  </span>
                )}
                {checks && (
                  <span className="flex gap-0.5" aria-hidden>
                    {checks.checks.map((c) => (
                      <span key={c.check_id} data-check={c.outcome} title={`${c.label}: ${t[`check_${c.outcome}`]}`} className={`size-2.5 rounded-sm ${CELL[c.outcome]}`} />
                    ))}
                  </span>
                )}
              </button>
            </li>
          )
        })}
      </ul>
      {reportState !== 'ready' && (
        <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{reportState === 'missing' ? t.reportMissing : t.reportError}</p>
      )}
    </div>
  )
}

export default { id: 'rep_chips', order: 30, Component: RepChips } satisfies PanelDef
