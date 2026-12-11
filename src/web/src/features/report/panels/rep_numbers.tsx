import { useState } from 'react'
import { TriangleAlert } from 'lucide-react'
import { useLang, useStrings } from '@/lib/i18n'
import { formatValue, isKnownUnit } from '../format'
import type { Session } from '../useAnalysisData'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

/** 手機上先顯示前幾項（metrics_meta 的順序＝後端排的重要程度），其餘展開。 */
const FIRST = 4

type Meta = Session['metrics_meta'][number]

function Row({ meta, value, attr }: { meta: Meta; value: number | null | undefined; attr: 'data-metric' | 'data-set-metric' }) {
  const t = useStrings(strings)
  const lang = useLang()
  const reasonKey = `null_${meta.null_reason ?? 'generic'}` as keyof typeof t
  return (
    <div {...{ [attr]: meta.key }} title={meta.description} className="flex items-baseline justify-between gap-(--gc-space-2) py-(--gc-space-1)">
      <dt className="min-w-0 text-(length:--gc-text-sm) text-(--gc-muted)">{meta.label}</dt>
      <dd className="flex shrink-0 flex-col items-end">
        <span data-value className="font-semibold tabular-nums">
          {formatValue(value, meta.unit, lang)}
        </span>
        {(value === null || value === undefined) && (
          <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t[reasonKey] ?? t.null_generic}</span>
        )}
      </dd>
    </div>
  )
}

/** 這一下的數字：欄位完全照 session 的 metrics_meta（標籤、單位、null 的原因），程式不寫死欄位。 */
function RepNumbers({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const [all, setAll] = useState(false)
  const { session, playhead, warnings } = ctx
  const rep = session.reps.find((r) => r.rep === playhead.rep) ?? session.reps[0]
  // 單位守門的第二層：合約之後多了前端不認得的單位，也不顯示，一樣留警告
  const unknown = session.metrics_meta.filter((m) => !isKnownUnit(m.unit)).map((m) => m.key)
  const hidden = [...warnings.flatMap((w) => (w.kind === 'unit' ? [w.key] : [])), ...unknown]
  const metas = session.metrics_meta.filter((m) => isKnownUnit(m.unit))
  const repMetas = rep ? metas.filter((m) => m.key in rep.metrics) : []
  const setMetas = metas.filter((m) => m.key in session.set_metrics)
  return (
    <div className="flex flex-col gap-(--gc-space-2)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">
        {t.numbers}
        {rep && <span className="ml-(--gc-space-2) font-normal text-(--gc-muted)">#{rep.rep}</span>}
      </h2>
      <dl className="flex flex-col divide-y divide-(--gc-border)">
        {repMetas.map((m, i) => (
          <div key={m.key} className={!all && i >= FIRST ? 'hidden min-[900px]:block' : undefined}>
            <Row meta={m} value={rep!.metrics[m.key]} attr="data-metric" />
          </div>
        ))}
      </dl>
      {repMetas.length > FIRST && (
        <button type="button" onClick={() => setAll((v) => !v)} className="self-start text-(length:--gc-text-sm) text-(--gc-accent) underline min-[900px]:hidden">
          {all ? t.showLess : fill(t.showAll, { n: repMetas.length })}
        </button>
      )}
      {setMetas.length > 0 && (
        <>
          <h3 className="mt-(--gc-space-1) text-(length:--gc-text-xs) font-semibold text-(--gc-muted)">{t.setNumbers}</h3>
          <dl className="flex flex-col divide-y divide-(--gc-border)">
            {setMetas.map((m) => (
              <Row key={m.key} meta={m} value={session.set_metrics[m.key]} attr="data-set-metric" />
            ))}
          </dl>
        </>
      )}
      {hidden.length > 0 && (
        <p data-testid="unit-warning" className="flex items-start gap-(--gc-space-2) text-(length:--gc-text-xs) text-(--gc-status-fix)">
          <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0" />
          {fill(t.unitWarning, { keys: hidden.join(', ') })}
        </p>
      )}
    </div>
  )
}

export default { id: 'rep_numbers', order: 50, Component: RepNumbers } satisfies PanelDef
