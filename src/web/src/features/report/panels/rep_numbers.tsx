import { TriangleAlert } from 'lucide-react'
import { NumberGrid, SectionTitle } from '@/components/hud/blocks'
import { labelOf } from '@/lib/coach/zh'
import { useLang, useStrings } from '@/lib/i18n'
import { formatValue } from '../format'
import type { Session } from '../useAnalysisData'
import type { PanelDef, PanelProps } from './index'
import strings, { fill } from './top.strings'

type Meta = Session['metrics_meta'][number]

/** 一格的值：照單位排版；null 寫「—」和原因（不顯示 0）。data-metric 讓測試對得到是哪個指標。 */
function Value({ meta, value, attr }: { meta: Meta; value: number | null | undefined; attr: 'data-metric' | 'data-set-metric' }) {
  const t = useStrings(strings)
  const lang = useLang()
  const reasonKey = `null_${meta.null_reason ?? 'generic'}` as keyof typeof t
  return (
    <span {...{ [attr]: meta.key }} title={meta.description} className="flex flex-col">
      <span data-value>{formatValue(value, meta.unit, lang)}</span>
      {(value === null || value === undefined) && (
        <span className="mt-1 font-sans text-xs font-normal opacity-60">{t[reasonKey] ?? t.null_generic}</span>
      )}
    </span>
  )
}

/** 名稱：中文照對照表，英文照 metrics_meta 的 label；同名的加上序號（數字格用名稱當 key）。 */
function useNames(metas: Meta[]): string[] {
  const lang = useLang()
  const seen = new Map<string, number>()
  return metas.map((m) => {
    const name = labelOf('metric', m.key, lang, m.label)
    const n = (seen.get(name) ?? 0) + 1
    seen.set(name, n)
    return n > 1 ? `${name} (${n})` : name
  })
}

/** 這一下的數字（細節收合裡）：欄位完全照 session 的 metrics_meta（名稱、單位、null 的原因），程式不寫死欄位。 */
function RepNumbers({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { session, playhead, warnings } = ctx
  const rep = session.reps.find((r) => r.rep === playhead.rep) ?? session.reps[0]
  // 單位不認得的指標已在 useAnalysisData 拿掉（session 照合約驗過，留下的單位都認得）；這裡只列警告
  const hidden = warnings.flatMap((w) => (w.kind === 'unit' ? [labelOf('metric', w.key, lang, w.label)] : []))
  const repMetas = rep ? session.metrics_meta.filter((m) => m.key in rep.metrics) : []
  const setMetas = session.metrics_meta.filter((m) => m.key in session.set_metrics)
  const repNames = useNames(repMetas)
  const setNames = useNames(setMetas)
  return (
    <section data-testid="rep-numbers">
      {rep && (
        <>
          <SectionTitle>{fill(t.numbers, { n: rep.rep })}</SectionTitle>
          <NumberGrid items={repMetas.map((m, i) => ({ label: repNames[i]!, value: <Value meta={m} value={rep.metrics[m.key]} attr="data-metric" /> }))} />
        </>
      )}
      {setMetas.length > 0 && (
        <>
          <SectionTitle>{t.setNumbers}</SectionTitle>
          <NumberGrid items={setMetas.map((m, i) => ({ label: setNames[i]!, value: <Value meta={m} value={session.set_metrics[m.key]} attr="data-set-metric" /> }))} />
        </>
      )}
      {hidden.length > 0 && (
        <p data-testid="unit-warning" className="mt-2 flex items-start gap-2 text-xs text-(--gc-fix)">
          <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0" />
          {fill(t.unitWarning, { keys: hidden.join(', ') })}
        </p>
      )}
    </section>
  )
}

export default { id: 'rep_numbers', order: 60, zone: 'details', Component: RepNumbers } satisfies PanelDef
