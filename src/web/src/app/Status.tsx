import { CircleCheck, CircleQuestionMark, TriangleAlert } from 'lucide-react'
import { useStrings } from '@/lib/i18n'
import shell from './strings'

export type StatusKind = 'ok' | 'fix' | 'unknown'

const STYLE = {
  ok: { Icon: CircleCheck, cls: 'text-(--gc-status-ok) bg-(--gc-status-ok-bg)' },
  fix: { Icon: TriangleAlert, cls: 'text-(--gc-status-fix) bg-(--gc-status-fix-bg)' },
  unknown: { Icon: CircleQuestionMark, cls: 'text-(--gc-status-unknown) bg-(--gc-status-unknown-bg)' },
} as const

/** 判斷狀態標籤：顏色＋圖示＋文字三者都有（色弱、黑白列印也分得出來）。label 不給就用預設字。 */
export function Status({ kind, label }: { kind: StatusKind; label?: string }) {
  const t = useStrings(shell)
  const { Icon, cls } = STYLE[kind]
  return (
    <span
      data-status={kind}
      className={`inline-flex items-center gap-(--gc-space-1) rounded-full px-(--gc-space-2) py-(--gc-space-1) text-(length:--gc-text-sm) font-medium ${cls}`}
    >
      <Icon aria-hidden className="size-4 shrink-0" />
      {label ?? t[`status_${kind}`]}
    </span>
  )
}
