import { useEffect, useId, useRef, useState, useSyncExternalStore } from 'react'
import { ChevronDown } from 'lucide-react'
import { Status, type StatusKind } from '@/app/Status'
import { enLabel, labelOf } from '@/lib/coach/zh'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import { sectionsFor, type Check, type CheckSectionProps } from './check-sections'
import { formatValue } from './format'
import strings from './panels/checklist.strings'
import { fill } from './panels/top.strings'
import type { Report } from './useAnalysisData'

// ---- 標亮哪一列：建議裡的連結點了就設這裡，檢查清單讀這裡（n 讓同一列連點兩次也會再捲一次）----
let focus: { checkId: string | null; n: number } = { checkId: null, n: 0 }
const listeners = new Set<() => void>()
const subscribe = (l: () => void) => {
  listeners.add(l)
  return () => listeners.delete(l)
}

export function focusCheck(checkId: string | null) {
  focus = { checkId, n: focus.n + 1 }
  for (const l of listeners) l()
}

export const useCheckFocus = () => useSyncExternalStore(subscribe, () => focus)

type T = Record<keyof typeof strings.en, string>

/**
 * 原因代號 → 這個語言的一句話。字串檔沒有時退回 lib/coach 的對照表（中文 ZH、英文 EN；查核原因、沒量到的原因）；
 * 都對不到才照原樣列出代號（不留空；後端會寫的代號由 zh.test.ts 守著）。
 */
export function reasonText(t: T, code: string | null | undefined, lang: Lang = 'en'): string | null {
  if (!code) return null
  const key = `reason_${code}`
  if (key in t) return t[key as keyof T]
  const known = lang === 'en' ? (enLabel('reason', code) ?? enLabel('nullReason', code)) : labelOf('reason', code, lang, '') || labelOf('nullReason', code, lang, '')
  return known || fill(t.reason_generic, { code })
}

/**
 * 這一列被「或」條件觸發時回那個特徵（`or:<feature>` 的 feature），否則 null。
 * 列上記的是主條件的值：沒過門檻也可能是要改，要寫明是哪個條件觸發的，不然看起來前後矛盾。
 */
export function orTriggerOf(c: Check): string | null {
  const m = /^or:(.+)$/.exec(c.rule.triggered_by ?? '')
  return m ? m[1]! : null
}

const OUTCOME: Record<Check['outcome'], StatusKind> = { ok: 'ok', fix: 'fix', undecidable: 'unknown' }
const num = (v: number) => String(Number(v.toFixed(2)))

function modelText(t: T, c: Check, lang: Lang): string {
  const m = c.model
  if (!m) return c.cross_check.status === 'not_visible' ? t.model_not_visible : c.cross_check.status === 'no_model_result' ? t.model_no_model_result : t.model_generic
  if (!m.judgeable) return t.modelNotJudgeable
  if (m.probability === null) return t.modelNoProbability
  const choice =
    m.choice === null ? t.modelNoChoice : m.choice === 'true' ? t.choice_true : m.choice === 'false' ? t.choice_false : labelOf('choice', String(m.choice), lang)
  return fill(t.modelLine, { choice, p: num(m.probability), yes: num(m.threshold_yes), no: num(m.threshold_no) })
}

/** 點開後的區塊（check-sections/ 的外掛）；沒有任何區塊時不顯示展開鈕。本票只做開合，內容由 D8b2 加。 */
export function Expand({ props }: { props: CheckSectionProps }) {
  const t = useStrings(strings)
  const id = useId()
  const [open, setOpen] = useState(false)
  const sections = sectionsFor(props)
  if (!sections.length) return null
  return (
    <div className="flex flex-col gap-(--gc-space-1)">
      <button
        type="button"
        data-expand
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-(--gc-tap) items-center gap-(--gc-space-1) self-start text-(length:--gc-text-xs) text-(--gc-accent)"
      >
        <ChevronDown aria-hidden className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`} />
        {open ? t.collapse : t.expand}
      </button>
      {open && (
        <div id={id} data-expand-area className="flex flex-col gap-(--gc-space-2) border-l-2 border-(--gc-border) pl-(--gc-space-2)">
          {sections.map(({ id: key, Component }) => (
            <Component key={key} {...props} />
          ))}
        </div>
      )}
    </div>
  )
}

/**
 * 檢查清單的一列：名稱｜規則「量到的值 對 門檻」（暫定、校正過的門檻加標示）｜模型「選項（機率，門檻）」｜查核結果｜結論。
 * 沒有模型結果、看不到、算不出來時都寫原因，不留空。資料照 reps[].checks[] 顯示，前端不重算。
 */
export function CheckRow({ check: c, report, highlighted }: { check: Check; report: Report; highlighted: boolean }) {
  const t = useStrings(strings)
  const lang = useLang()
  const ref = useRef<HTMLLIElement>(null)
  const { n } = useCheckFocus()
  useEffect(() => {
    if (highlighted) ref.current?.scrollIntoView({ block: 'center' })
  }, [highlighted, n])
  const r = c.rule
  const tag = r.value_status === 'source' ? null : t[`status_${r.value_status}`]
  const reason = reasonText(t, c.cross_check.reason_code ?? r.null_reason, lang)
  const orFeature = orTriggerOf(c)
  return (
    <li
      ref={ref}
      data-check-row
      data-check-id={c.check_id}
      data-outcome={c.outcome}
      data-cross={c.cross_check.status}
      data-highlighted={highlighted}
      className={`flex scroll-mt-24 flex-col gap-(--gc-space-1) rounded-(--gc-radius) p-(--gc-space-2) ${highlighted ? 'bg-(--gc-status-unknown-bg) ring-2 ring-(--gc-accent)' : ''}`}
    >
      <div className="flex items-start justify-between gap-(--gc-space-2)">
        <span className="min-w-0 font-semibold">{labelOf('rule', c.rule_id, lang, c.label)}</span>
        <Status kind={OUTCOME[c.outcome]} label={t[`outcome_${c.outcome}`]} />
      </div>
      <dl className="grid grid-cols-1 gap-x-(--gc-space-2) text-(length:--gc-text-sm) min-[480px]:grid-cols-[minmax(0,auto)_minmax(0,1fr)] min-[480px]:gap-y-0.5">
        <dt className="text-(length:--gc-text-xs) text-(--gc-muted) min-[480px]:text-(length:--gc-text-sm)">{t.rule}</dt>
        <dd data-rule className="tabular-nums">
          <span data-rule-value>{formatValue(r.value, r.unit, lang)}</span> {t.vs}{' '}
          <span data-threshold>
            {r.op} {formatValue(r.threshold, r.unit, lang)}
          </span>
          {tag && (
            <span data-value-status={r.value_status} className="ml-(--gc-space-1) inline-block rounded-sm border border-dashed border-(--gc-muted) px-1 text-(length:--gc-text-xs) text-(--gc-muted)">
              {tag}
            </span>
          )}
          {orFeature && (
            <span data-or-trigger className="block text-(length:--gc-text-xs) text-(--gc-muted)">
              {fill(t.triggeredByOr, { feature: labelOf('metric', orFeature, lang) })}
            </span>
          )}
        </dd>
        <dt className="text-(length:--gc-text-xs) text-(--gc-muted) min-[480px]:text-(length:--gc-text-sm)">{t.model}</dt>
        <dd data-model className="tabular-nums">
          {modelText(t, c, lang)}
        </dd>
        <dt className="text-(length:--gc-text-xs) text-(--gc-muted) min-[480px]:text-(length:--gc-text-sm)">{t.cross}</dt>
        <dd data-cross-label>{t[`cross_${c.cross_check.status}`]}</dd>
      </dl>
      {reason && (
        <p data-reason className="text-(length:--gc-text-xs) text-(--gc-muted)">
          {reason}
        </p>
      )}
      <Expand props={{ target: 'check', check: c, report }} />
    </li>
  )
}
