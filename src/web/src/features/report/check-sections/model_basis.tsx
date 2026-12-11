import { useStrings } from '@/lib/i18n'
import { fill } from '../panels/top.strings'
import type { CheckSectionDef, CheckSectionProps } from './index'
import strings from './sections.strings'

const num = (v: number) => String(Number(v.toFixed(2)))

/**
 * 模型那一半的根據：題目原文、模型回傳的每個選項機率（CSS 長條）、裁定門檻（0.7／0.3 是提案值，未校正）。
 * 門檻比的是「有這個錯」的機率（是非題＝true；單選題＝題庫標成「有」的選項加總，C8 起有 large 時只算 large），由後端算好。
 * 機率是模型自己回的，沒有校準；畫面照報告這一列的 model 顯示，不重算。沒問模型的列不顯示這塊。
 */
function ModelBasis(props: CheckSectionProps) {
  const t = useStrings(strings)
  if (props.target !== 'check' || !props.check.model) return null
  const m = props.check.model
  // 是非題的 true／false、單選題常見的 none／slight／large／cannot_tell 有字串；其他選項照原樣（題庫自訂的名字）
  const optionLabel = (k: string) => {
    const key = `opt_${k}`
    return key in t ? t[key as keyof typeof t] : k
  }
  const options = Object.entries(m.probabilities ?? {})
  return (
    <div data-section="model_basis" className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)">
      <h4 className="text-(length:--gc-text-xs) font-semibold">{t.modelTitle}</h4>
      <p className="flex flex-col">
        <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.question}</span>
        <span data-question>{m.question_text}</span>
      </p>
      {options.length > 0 ? (
        <ul className="flex flex-col gap-(--gc-space-1)">
          {options.map(([key, p]) => {
            const picked = m.choice !== null && String(m.choice) === key
            return (
              <li key={key} data-option={key} data-p={p} className="grid grid-cols-[4rem_minmax(0,1fr)_3rem] items-center gap-(--gc-space-2)">
                <span className={picked ? 'font-semibold' : ''}>
                  {optionLabel(key)}
                  {picked && <span className="sr-only"> ({t.picked})</span>}
                </span>
                <span className="h-3 overflow-hidden rounded-sm bg-(--gc-status-unknown-bg)" aria-hidden>
                  <span
                    data-prob-bar
                    className={`block h-full ${picked ? 'bg-(--gc-accent)' : 'bg-(--gc-muted)'}`}
                    style={{ width: `${p * 100}%` }}
                  />
                </span>
                <span data-prob className="text-right tabular-nums">
                  {num(p)}
                </span>
              </li>
            )
          })}
        </ul>
      ) : (
        <p data-no-probabilities className="text-(--gc-muted)">
          {m.judgeable ? t.noProbabilities : t.notJudgeable}
        </p>
      )}
      <p data-model-thresholds data-yes={m.threshold_yes} data-no={m.threshold_no} className="tabular-nums">
        {fill(t.thresholds, { yes: num(m.threshold_yes), no: num(m.threshold_no) })}
        <span data-threshold-tag className="ml-(--gc-space-1) inline-block rounded-sm whitespace-nowrap border border-dashed border-(--gc-muted) px-1 text-(length:--gc-text-xs) text-(--gc-muted)">
          {t.uncalibrated}
        </span>
      </p>
      <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{fill(t.modelBy, { provider: m.provider, model: m.model })}</p>
    </div>
  )
}

export default {
  id: 'model_basis',
  order: 20,
  target: 'check',
  when: (p) => p.target === 'check' && p.check.model !== null,
  Component: ModelBasis,
} satisfies CheckSectionDef
