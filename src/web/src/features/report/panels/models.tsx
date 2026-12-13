import type { ReactNode } from 'react'
import { SectionTitle } from '@/components/hud/blocks'
import { labelOf } from '@/lib/coach/zh'
import { useLang, useStrings } from '@/lib/i18n'
import strings from './coach.strings'
import type { PanelDef, PanelProps } from './index'
import { fill } from './top.strings'

/** 秒數一位小數；不到 0.1 秒寫「<0.1」（不寫成 0.0 秒）。 */
const sec = (ms: number) => (ms < 50 ? '<0.1' : (ms / 1000).toFixed(1))

/**
 * 這次用到的模型與耗時（細節收合裡，Spec：評審看得到多代理架構真的在跑）：骨架、決策模型、LLM、查核方式，
 * 和每一步花幾秒（只列有花時間的步驟）。只列文字，耗時長條圖與證據幀展開是 ROY-626。模型名稱照原樣（不是原始代號，不翻）。
 */
function Models({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { session, report } = ctx
  const judge = report?.reps.flatMap((r) => r.checks).find((c) => c.model)?.model?.model ?? null
  const llm = report ? (report.meta.llm_fallback ? t.llmFallback : report.meta.model) : null
  const rows: [string, ReactNode][] = [
    [t.model_pose, <span key="pose" data-model-name>{session.model.pose}</span>],
    [t.model_judge, judge ? <span key="judge" data-model-name>{judge}</span> : t.none],
    [t.model_llm, llm ? <span key="llm" data-model-name={!report?.meta.llm_fallback || undefined}>{llm}</span> : '—'],
    [t.model_verify, report ? (report.meta.verified_by ? t.verifyOn : t.none) : '—'],
  ]
  const stages = report?.trace.stages.filter((s) => (s.ms ?? 0) > 0) ?? []
  return (
    <section data-testid="models">
      <SectionTitle right={report && fill(t.total, { sec: sec(report.trace.total_ms) })}>{t.modelsTitle}</SectionTitle>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13px]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="opacity-60">{label}</dt>
            <dd className="truncate text-right">{value}</dd>
          </div>
        ))}
      </dl>
      {stages.length > 0 && (
        <ul className="mt-3 flex flex-col gap-1 text-[13px]">
          {stages.map((s) => (
            <li key={s.id} data-stage={s.id} className="flex justify-between gap-3">
              <span className="opacity-70">{labelOf('stage', s.id, lang, s.name[lang])}</span>
              <span className="tabular-nums">{fill(t.sec, { sec: sec(s.ms!) })}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export default { id: 'models', order: 190, zone: 'details', Component: Models } satisfies PanelDef
