import { EyeOff } from 'lucide-react'
import { useStrings } from '@/lib/i18n'
import strings from './advice.strings'
import type { PanelDef, PanelProps } from './index'

/** 看不到的項目：報告的 cannot_judge 照單列出（項目＋原因），集中在這一區，不佔「要改的」名額。 */
function NotVisible({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const report = ctx.report
  if (!report) return null
  const label = (topic: string) => report.reps.flatMap((r) => r.checks).find((c) => c.rule_id === topic)?.label ?? topic.replace(/_/g, ' ')
  return (
    <div data-testid="not-visible" className="flex flex-col gap-(--gc-space-2)">
      <h2 className="flex items-center gap-(--gc-space-2) text-(length:--gc-text-sm) font-semibold">
        <EyeOff aria-hidden className="size-4 text-(--gc-status-unknown)" />
        {t.nvTitle}
      </h2>
      <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.nvNote}</p>
      <ul className="flex flex-col divide-y divide-(--gc-border)">
        {report.cannot_judge.map((c) => (
          <li key={c.topic} data-cannot-judge={c.topic} className="flex flex-col py-(--gc-space-1)">
            <span className="font-semibold">{label(c.topic)}</span>
            <span data-reason className="text-(length:--gc-text-sm) text-(--gc-muted)">
              {c.reason}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

export default {
  id: 'not_visible',
  order: 90,
  when: (ctx) => (ctx.report?.cannot_judge.length ?? 0) > 0,
  Component: NotVisible,
} satisfies PanelDef
