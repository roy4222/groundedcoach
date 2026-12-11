import { ExternalLink } from 'lucide-react'
import { useLang, useStrings } from '@/lib/i18n'
import { formatValue } from '../format'
import { fill } from '../panels/top.strings'
import type { CheckSectionDef, CheckSectionProps } from './index'
import strings from './sections.strings'

const label = 'text-(length:--gc-text-xs) text-(--gc-muted)'

/**
 * 規則那一半的根據：規則代號、量到的值、門檻、誰觸發（主條件或「或」條件，C1 的 rule.triggered_by）、門檻值的狀態（來源值／提案值／校正值）、出處（標題＋讀取日，可點）。
 * 全部照報告這一列（reps[].checks[] 的 rule、source）顯示；出處沒有就寫沒有，不補網址。
 */
function RuleBasis(props: CheckSectionProps) {
  const t = useStrings(strings)
  const lang = useLang()
  if (props.target !== 'check') return null
  const { check: c } = props
  const r = c.rule
  return (
    <div data-section="rule_basis" className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)">
      <h4 className="text-(length:--gc-text-xs) font-semibold">{t.ruleTitle}</h4>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-(--gc-space-2) gap-y-0.5">
        <dt className={label}>{t.ruleId}</dt>
        <dd>
          <code data-rule-id>{c.rule_id}</code>
        </dd>
        <dt className={label}>{t.measured}</dt>
        <dd data-measured className="tabular-nums">
          {formatValue(r.value, r.unit, lang)}
        </dd>
        <dt className={label}>{t.threshold}</dt>
        <dd data-basis-threshold className="tabular-nums">
          {r.op} {formatValue(r.threshold, r.unit, lang)}
        </dd>
        {r.triggered_by !== null && (
          <>
            <dt className={label}>{t.triggeredBy}</dt>
            <dd data-triggered-by={r.triggered_by}>
              {r.triggered_by === 'primary'
                ? fill(t.trig_primary, { feature: r.feature })
                : fill(t.trig_or, { feature: r.triggered_by.slice('or:'.length) })}
            </dd>
          </>
        )}
        <dt className={label}>{t.valueStatus}</dt>
        <dd>
          <span
            data-basis-value-status={r.value_status}
            className={`rounded-sm px-1 text-(length:--gc-text-xs) ${r.value_status === 'source' ? 'border border-(--gc-border)' : 'border border-dashed border-(--gc-muted) text-(--gc-muted)'}`}
          >
            {t[`vs_${r.value_status}`]}
          </span>
        </dd>
        <dt className={label}>{t.source}</dt>
        <dd data-source>
          {c.source ? (
            <span className="flex flex-col">
              <a
                data-source-link
                href={c.source.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-(--gc-space-1) break-words text-(--gc-accent) underline"
              >
                {c.source.title}
                <ExternalLink aria-hidden className="size-3 shrink-0" />
              </a>
              <span data-accessed={c.source.accessed} className={label}>
                {fill(t.accessed, { date: c.source.accessed })}
              </span>
            </span>
          ) : (
            <span data-no-source className="text-(--gc-muted)">
              {t.noSource}
            </span>
          )}
        </dd>
      </dl>
    </div>
  )
}

export default { id: 'rule_basis', order: 10, target: 'check', Component: RuleBasis } satisfies CheckSectionDef
