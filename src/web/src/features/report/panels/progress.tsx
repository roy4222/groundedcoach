import { useId, useState, type ComponentType } from 'react'
import { ChevronDown, Copy } from 'lucide-react'
import { getTimings } from '@/lib/api/client'
import { currentSource } from '@/lib/api/source'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import type { Report } from '../useAnalysisData'
import type { PanelDef, PanelProps } from './index'
import strings from './progress.strings'
import { fill } from './top.strings'

type Stage = Report['trace']['stages'][number]
type T = Record<keyof typeof strings.en, string>

/**
 * D8a5（ROY-643）的共用元件 `components/ProgressLog.tsx`（props：stages、totalMs、expandable）：有就用它列每次 MCP 呼叫；
 * 那張合併前找不到，改用本檔的 McpCalls（同一份 stages[].tool_calls）。
 */
type ProgressLogProps = { stages: Stage[]; totalMs: number | null; expandable: boolean }
const progressLogModule = Object.values(
  import.meta.glob<{ ProgressLog?: ComponentType<ProgressLogProps>; default?: ComponentType<ProgressLogProps> }>(
    '/src/components/ProgressLog.tsx',
    { eager: true },
  ),
)[0]
const ProgressLog = progressLogModule?.ProgressLog ?? progressLogModule?.default

const fmtMs = (ms: number) => `${Number(ms.toFixed(1))} ms`
const stageName = (s: Stage, lang: Lang) => (lang === 'zh' ? (s.name.zh ?? s.name.en) : s.name.en)

/** 兩台機器（瀏覽器、後端）時鐘可能差一點：對時間時前後各放這麼多。 */
const CLOCK_SLACK_MS = 120_000

/**
 * 瀏覽器這端這份報告的那次上傳（D8a1 的 getTimings()；POST /api/jobs）。getTimings() 沒記 job_id，
 * 只能這樣對：同一個資料來源模式、上傳結束時間落在這個工作的時間範圍內（第一站開始到 +total_ms，前後各放 CLOCK_SLACK_MS）。
 * 對不到（直接開舊報告、從別台上傳）就是 null，畫面寫 TBD，不拿別次上傳充數。
 */
function uploadFor(stages: Stage[], totalMs: number) {
  const starts = stages.flatMap((s) => (s.started_at ? [Date.parse(s.started_at)] : [])).filter(Number.isFinite)
  if (!starts.length) return null
  let mode: string
  try {
    mode = currentSource().mode
  } catch {
    return null
  }
  const from = Math.min(...starts) - CLOCK_SLACK_MS
  const to = Math.min(...starts) + totalMs + CLOCK_SLACK_MS
  return (
    getTimings()
      .filter((x) => x.method === 'POST' && x.path === '/api/jobs' && x.ok && x.mode === mode && x.at >= from && x.at <= to)
      .at(-1) ?? null
  )
}

function McpCalls({ stages, t, lang }: { stages: Stage[]; t: T; lang: Lang }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const n = stages.reduce((a, s) => a + s.tool_calls.length, 0)
  return (
    <div className="flex flex-col gap-(--gc-space-1)">
      <button
        type="button"
        data-mcp-toggle
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-(--gc-tap) items-center gap-(--gc-space-1) self-start text-(length:--gc-text-sm) text-(--gc-accent)"
      >
        <ChevronDown aria-hidden className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`} />
        {fill(t.calls, { n })}
      </button>
      {open &&
        (n === 0 ? (
          <p id={id} className="text-(length:--gc-text-sm) text-(--gc-muted)">
            {t.noCalls}
          </p>
        ) : (
          <ul id={id} data-mcp-calls className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)">
            {stages
              .filter((s) => s.tool_calls.length > 0)
              .map((s) => (
                <li key={s.id} data-mcp-stage={s.id}>
                  <span className="font-semibold">{stageName(s, lang)}</span>
                  <ol className="ml-(--gc-space-3) list-decimal">
                    {s.tool_calls.map((c, i) => (
                      <li key={i} data-mcp-call={c.name} data-kind={c.kind} data-ms={c.ms} data-ok={c.ok} className="tabular-nums">
                        <span className="text-(--gc-muted)">{c.kind}</span> <code>{c.name}</code> <span data-call-ms>{fmtMs(c.ms)}</span>
                        {!c.ok && <span className="ml-(--gc-space-1) text-(--gc-status-fix)">{t.callFailed}</span>}
                        {c.stub && <span className="ml-(--gc-space-1) text-(--gc-muted)">（{t.stub}）</span>}
                      </li>
                    ))}
                  </ol>
                </li>
              ))}
          </ul>
        ))}
    </div>
  )
}

/**
 * 每一步花多久：報告的 trace（D1e 在工作結束時寫入）每一步一條 CSS 長條，長度＝這一步毫秒 ÷ 合計（total_ms）。
 * 沒量到（ms 是 null）寫 TBD、不畫長條，不寫 0 也不估。瀏覽器這端的上傳另列。排在最後、預設收合。
 */
function Progress({ ctx }: PanelProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const id = useId()
  const [open, setOpen] = useState(false)
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle')
  const report = ctx.report
  if (!report) return null
  const { job_id, total_ms: total, stages } = report.trace
  const upload = open ? uploadFor(stages, total) : null
  const measured = stages.flatMap((s) => (s.ms === null ? [] : [s.ms]))
  const sum = measured.reduce((a, b) => a + b, 0)
  const doCopy = async () => {
    const now = uploadFor(stages, total)
    const payload = {
      session_id: report.session_id,
      job_id,
      total_ms: total,
      stages,
      browser: { upload_ms: now?.ms ?? null, upload_status: now?.status ?? null },
    }
    try {
      await navigator.clipboard.writeText(JSON.stringify(payload, null, 2))
      setCopy('copied')
    } catch {
      setCopy('failed')
    }
  }
  return (
    <div data-testid="latency" className="flex flex-col gap-(--gc-space-2)">
      <h2 className="text-(length:--gc-text-sm) font-semibold">
        <button
          type="button"
          data-latency-toggle
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((v) => !v)}
          className="flex min-h-(--gc-tap) w-full items-center justify-between gap-(--gc-space-2) text-left"
        >
          {t.title}
          <span className="flex items-center gap-(--gc-space-1) text-(length:--gc-text-xs) font-normal text-(--gc-accent)">
            {open ? t.hide : t.show}
            <ChevronDown aria-hidden className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`} />
          </span>
        </button>
      </h2>
      {open && (
        <div id={id} className="flex flex-col gap-(--gc-space-2)">
          <div className="flex flex-wrap items-center justify-between gap-(--gc-space-2)">
            <p className="tabular-nums">
              <span data-total-ms={total} className="font-semibold">
                {fill(t.total, { ms: fmtMs(total) })}
              </span>{' '}
              <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{fill(t.job, { id: job_id })}</span>
            </p>
            <button
              type="button"
              data-copy
              data-copy-state={copy}
              onClick={() => void doCopy()}
              className="inline-flex min-h-(--gc-tap) items-center gap-(--gc-space-1) rounded-(--gc-radius) border border-(--gc-border) px-(--gc-space-2) text-(length:--gc-text-sm)"
            >
              <Copy aria-hidden className="size-4" />
              {copy === 'copied' ? t.copied : copy === 'failed' ? t.copyFailed : t.copy}
            </button>
          </div>
          <ol data-stage-bars className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)">
            {stages.map((s) => {
              const pct = s.ms === null || total <= 0 ? 0 : Math.min(100, (s.ms / total) * 100)
              return (
                <li
                  key={s.id}
                  data-stage={s.id}
                  data-state={s.state}
                  data-ms={s.ms ?? ''}
                  className="grid grid-cols-[minmax(0,8.5rem)_minmax(0,1fr)_5.5rem] items-center gap-(--gc-space-2)"
                >
                  <span className="truncate">
                    {stageName(s, lang)}
                    {s.state !== 'done' && <span className="text-(length:--gc-text-xs) text-(--gc-muted)"> · {t[`state_${s.state}`]}</span>}
                  </span>
                  <span
                    data-bar-track
                    className={`h-3 overflow-hidden rounded-sm ${s.ms === null ? 'border border-dashed border-(--gc-muted)' : 'bg-(--gc-status-unknown-bg)'}`}
                  >
                    {s.ms !== null && <span data-bar className="block h-full bg-(--gc-accent)" style={{ width: `${pct}%` }} />}
                  </span>
                  <span data-stage-ms className="text-right tabular-nums">
                    {s.ms === null ? t.tbd : fmtMs(s.ms)}
                  </span>
                </li>
              )
            })}
          </ol>
          {Math.abs(sum - total) >= 0.05 && (
            <p data-sum-note className="text-(length:--gc-text-xs) text-(--gc-muted)">
              {fill(t.sumNote, { ms: fmtMs(sum) })}
            </p>
          )}
          <div className="flex flex-col border-t border-(--gc-border) pt-(--gc-space-2) text-(length:--gc-text-sm)">
            <span className="text-(length:--gc-text-xs) font-semibold text-(--gc-muted)">{t.browser}</span>
            <p data-browser-upload data-ms={upload?.ms ?? ''} className="flex justify-between gap-(--gc-space-2) tabular-nums">
              {upload ? (
                <>
                  <span>{t.upload}</span>
                  <span>{fmtMs(upload.ms)}</span>
                </>
              ) : (
                <span className="text-(--gc-muted)">{t.noUpload}</span>
              )}
            </p>
          </div>
          {ProgressLog ? <ProgressLog stages={stages} totalMs={total} expandable /> : <McpCalls stages={stages} t={t} lang={lang} />}
        </div>
      )}
    </div>
  )
}

export default { id: 'progress', order: 100, when: (ctx) => ctx.report !== null, Component: Progress } satisfies PanelDef
