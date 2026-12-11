import { Trash2 } from 'lucide-react'
import { Section } from '@contracts/report'
import { HTML_LANG, useStrings } from '@/lib/i18n'
import { reasonText } from '../CheckRow'
import type { Sentence } from '../check-sections'
import { StatusBadge } from '../StatusBadge'
import { sentenceIds } from './advice'
import strings from './before_after.strings'
import checklistStrings from './checklist.strings'
import type { PanelDef, PanelProps } from './index'
import { fill } from './top.strings'

/** 右邊一句：留下來的照查核結果標記（改寫的附原句）；被刪的整句劃掉、標「已刪除」。兩種都附原因。 */
function AfterItem({ s, removed }: { s: Sentence; removed: boolean }) {
  const t = useStrings(strings)
  const ct = useStrings(checklistStrings)
  const v = s.verifier
  const reason = removed || v.status !== 'verified' ? reasonText(ct, v.reason_code) : null
  return (
    <li data-ba-sentence={s.id} data-ba-status={removed ? 'removed' : v.status} className="flex flex-col gap-(--gc-space-1) py-(--gc-space-2)">
      <div className="flex items-start gap-(--gc-space-2)">
        {removed ? (
          <span
            data-ba-removed
            className="inline-flex shrink-0 items-center gap-(--gc-space-1) rounded-full border border-(--gc-status-fix) bg-(--gc-status-fix-bg) px-(--gc-space-2) py-0.5 text-(length:--gc-text-xs) font-medium text-(--gc-status-fix)"
          >
            <Trash2 aria-hidden className="size-3.5 shrink-0" />
            {t.removed}
          </span>
        ) : (
          <StatusBadge kind={v.status} />
        )}
        <div className="flex min-w-0 flex-col gap-(--gc-space-1)">
          {!removed && v.status === 'rewritten' && v.original_text !== null && (
            <p className="text-(length:--gc-text-xs) text-(--gc-muted)">
              {t.rewrittenFrom} <del data-ba-original>{v.original_text}</del>
            </p>
          )}
          {removed ? (
            <del data-ba-text className="text-(--gc-muted) decoration-(--gc-status-fix)">
              {s.text}
            </del>
          ) : (
            <p data-ba-text>{s.text}</p>
          )}
        </div>
      </div>
      {reason && (
        <p data-ba-reason className="text-(length:--gc-text-xs) text-(--gc-muted)">
          {reason}
        </p>
      )}
    </li>
  )
}

/**
 * 修前／修後對照：左邊是同一場 System 1（期中沒查核的簡單教練）的原文，逐字顯示、不轉 Markdown；
 * 右邊是查核後的句子（照四段順序），被改寫的附原句、被刪的（report.removed）劃掉。上方寫改寫、刪除各幾句。
 * 只在報告有 system1 區塊時出現；模型名稱讀 system1.model。
 */
function BeforeAfter({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const report = ctx.report
  const s1 = report?.system1
  if (!report || !s1) return null
  const byId = new Map(report.claims.map((c) => [c.id, c]))
  const inSections = Section.options.flatMap((key) => sentenceIds(report.sections, key).flatMap((id) => byId.get(id) ?? []))
  // 四段沒指到的句子也列在後面：對照要看得到每一句查核後的樣子，句數才對得上
  const seen = new Set(inSections.map((c) => c.id))
  const kept = [...inSections, ...report.claims.filter((c) => !seen.has(c.id))]
  const rewritten = kept.filter((c) => c.verifier.status === 'rewritten').length
  const removed = report.removed.length
  return (
    <div data-testid="before-after" data-rewritten-count={rewritten} data-removed-count={removed} className="@container flex flex-col gap-(--gc-space-2)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">{t.title}</h2>
      <p data-ba-summary className="text-(length:--gc-text-sm) font-medium">
        {fill(t.summary, { rewritten, removed })}
      </p>
      <div className="grid items-start gap-(--gc-space-3) @md:grid-cols-2">
        <div data-side="before" className="flex min-w-0 flex-col gap-(--gc-space-1) rounded-(--gc-radius) border border-dashed border-(--gc-border) bg-(--gc-bg) p-(--gc-space-2)">
          <h3 className="text-(length:--gc-text-xs) font-semibold text-(--gc-muted)">{t.beforeTitle}</h3>
          <p data-s1-model className="font-mono text-(length:--gc-text-xs) break-all text-(--gc-muted)">
            {fill(t.model, { model: s1.model })}
          </p>
          <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.beforeNote}</p>
          {s1.text !== null ? (
            <p data-s1-text lang={HTML_LANG[s1.lang]} className="text-(length:--gc-text-sm) break-words whitespace-pre-wrap">
              {s1.text}
            </p>
          ) : (
            <p data-s1-error role="status" className="text-(length:--gc-text-sm) text-(--gc-status-fix)">
              {fill(t.failed, { error: s1.error ?? '' })}
            </p>
          )}
        </div>
        <div data-side="after" className="flex min-w-0 flex-col rounded-(--gc-radius) border border-(--gc-border) p-(--gc-space-2)">
          <h3 className="text-(length:--gc-text-xs) font-semibold text-(--gc-muted)">{t.afterTitle}</h3>
          <ul className="flex flex-col divide-y divide-(--gc-border) text-(length:--gc-text-sm)">
            {kept.map((s) => (
              <AfterItem key={s.id} s={s} removed={false} />
            ))}
            {report.removed.map((s) => (
              <AfterItem key={s.id} s={s} removed />
            ))}
          </ul>
        </div>
      </div>
    </div>
  )
}

export default {
  id: 'before_after',
  order: 85,
  when: (ctx) => !!ctx.report?.system1,
  Component: BeforeAfter,
} satisfies PanelDef
