import { EyeOff } from 'lucide-react'
import { SectionTitle } from '@/components/hud/blocks'
import { topicLabel } from '@/lib/coach/zh'
import { useLang, useStrings } from '@/lib/i18n'
import strings from './coach.strings'
import type { PanelDef, PanelProps } from './index'

/** 看不到的項目（細節收合裡）：報告的 cannot_judge 照單列出（項目＋原因），不佔「要改」的名額。 */
function NotVisible({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const report = ctx.report
  if (!report) return null
  // 項目名：規則代號照規則表，骨架點量不到的（手腕彎曲、握法、負重…）照 TOPIC 表；中文介面不露英文（P0-4）
  const label = (topic: string) => topicLabel(topic, lang, report.reps.flatMap((r) => r.checks).find((c) => c.rule_id === topic)?.label)
  return (
    <section data-testid="not-visible">
      <SectionTitle right={<EyeOff aria-hidden className="size-4" />}>{t.nvTitle}</SectionTitle>
      <p className="mb-2 text-xs opacity-60">{t.nvNote}</p>
      <ul className="flex flex-col gap-2">
        {report.cannot_judge.map((c) => (
          <li key={c.topic} data-cannot-judge={c.topic} className="flex flex-col">
            <span className="text-[15px] font-semibold">{label(c.topic)}</span>
            <span data-reason className="text-[13px] opacity-60">
              {c.reason}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default {
  id: 'not_visible',
  order: 135,
  zone: 'details',
  when: (ctx) => (ctx.report?.cannot_judge.length ?? 0) > 0,
  Component: NotVisible,
} satisfies PanelDef
