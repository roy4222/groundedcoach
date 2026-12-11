import { CircleCheck, CircleQuestionMark, PencilLine, TriangleAlert } from 'lucide-react'
import { useStrings } from '@/lib/i18n'
import strings from './panels/advice.strings'

/** 一句建議的查核標記：查核器的三種結果，加上前端自己擋下的「缺根據」（句子沒連到任何檢查）。 */
export type BadgeKind = 'verified' | 'rewritten' | 'undecidable' | 'no_basis'

const STYLE: Record<BadgeKind, { Icon: typeof CircleCheck; cls: string }> = {
  verified: { Icon: CircleCheck, cls: 'text-(--gc-status-ok) bg-(--gc-status-ok-bg) border-transparent' },
  // 已改寫和已查核要一眼分得出來：不同圖示、外框虛線、強調色
  rewritten: { Icon: PencilLine, cls: 'text-(--gc-accent) bg-(--gc-surface) border-dashed border-(--gc-accent)' },
  undecidable: { Icon: CircleQuestionMark, cls: 'text-(--gc-status-unknown) bg-(--gc-status-unknown-bg) border-transparent' },
  no_basis: { Icon: TriangleAlert, cls: 'text-(--gc-status-fix) bg-(--gc-status-fix-bg) border-(--gc-status-fix)' },
}

/** 顏色＋圖示＋文字三者都有（色弱、黑白列印也分得出來）。 */
export function StatusBadge({ kind }: { kind: BadgeKind }) {
  const t = useStrings(strings)
  const { Icon, cls } = STYLE[kind]
  return (
    <span
      data-badge={kind}
      className={`inline-flex shrink-0 items-center gap-(--gc-space-1) rounded-full border px-(--gc-space-2) py-0.5 text-(length:--gc-text-xs) font-medium ${cls}`}
    >
      <Icon aria-hidden className="size-3.5 shrink-0" />
      {t[`badge_${kind}`]}
    </span>
  )
}
