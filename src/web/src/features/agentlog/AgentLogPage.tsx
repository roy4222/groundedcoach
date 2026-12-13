import { ArrowRight, ChevronDown, ChevronRight, CircleAlert, CircleCheck, Server } from 'lucide-react'
import { Fragment, useState, type ReactNode } from 'react'
import { useLang, useStrings } from '@/lib/i18n'
import raw from './fixture.json'
import strings from './strings'

/**
 * Agent 流程紀錄（ROY-787 prototype，給海報截圖）。
 * 資料是 12/13 21:40 真後端跑的一組彎舉（fixture.json，由 mcp_audit／judge_calls／llm_calls／job_events／report 整理）。
 * 所有數字都在這裡從 fixture 算，不寫死。Verifier 這一版是程式內查核，稽核檔裡 0 次 MCP，照實畫。
 */

type Answer = { q: string; choice: string | null; p: number | null; judgeable?: boolean | null }
type Call = {
  t_start_s: number
  kind: string
  name: string
  namespace: string
  ok: boolean
  ms: number
  client_ms: number
  step_id: string
  step_name: string
  rep?: number
  model?: string
  model_latency_ms?: number
  cost_usd?: number
  outcome?: string
  error_type?: string | null
  answers?: Answer[]
}
type Sentence = { id: string; text: string; type: string; rule_id: string | null; status: string; check: string; reason_code: string | null }
type Fixture = {
  job_id: string
  started_at: string
  total_ms: number
  reps_counted: number
  namespaces: string[]
  judge_model: string
  coach_model: string
  calls: Call[]
  llm_call: { t_start_s: number; model: string; provider: string; latency_ms: number; prompt_tokens: number; completion_tokens: number; cost_usd: number; schema_ok: boolean; error: string | null; finish_reason: string; prompt_ref: string; fallback_from: string | null }
  verifier: { t_start_s: number; ms: number; mcp_calls: number; passed: Sentence[]; blocked: Sentence[]; cannot_judge: { topic: string; reason: string }[] }
  stages: { id: string; ms: number; state: string; t_start_s: number | null }[]
}
const fx = raw as unknown as Fixture

const AGENT: Record<string, string> = {
  vision: 'Vision',
  judge: 'Judge agent',
  coach: 'Coach agent',
  verifier: 'Verifier',
  profile: 'Profile',
  standards: 'Standards',
  session: 'Session',
}
const STEP_ZH: Record<string, string> = {
  profile: '讀個人檔',
  standards: '讀動作標準',
  pose: '分析影片',
  judge: '問決策模型',
  rest: '休息建議',
  coach: 'Coach',
  persist: '存報告',
}
const NS_COLOR: Record<string, string> = {
  vision: '#2dd4bf',
  judge: '#facc15',
  coach: '#c084fc',
  verifier: '#a3e635',
  profile: '#38bdf8',
  standards: '#38bdf8',
  session: '#38bdf8',
}

const failed = (c: Call) => !c.ok || (c.outcome !== undefined && c.outcome !== 'ok')
function median(xs: number[]): number {
  const s = [...xs].sort((a, b) => a - b)
  const m = Math.floor(s.length / 2)
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2
}
function dur(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`
}
function fill(tpl: string, vars: Record<string, string | number>): string {
  return tpl.replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k] ?? ''))
}
const shortModel = (m: string) => m.replace(/-\d{8}$/, '')

function byNs(ns: string) {
  const cs = fx.calls.filter((c) => c.namespace === ns)
  return { n: cs.length, median: cs.length ? median(cs.map((c) => c.ms)) : 0 }
}
const stageMs = (id: string) => fx.stages.find((s) => s.id === id)?.ms ?? 0

export default function AgentLogPage() {
  const t = useStrings(strings)
  const lang = useLang()
  const nFail = fx.calls.filter(failed).length
  const cost = fx.calls.reduce((a, c) => a + (c.cost_usd ?? 0), 0) + fx.llm_call.cost_usd
  const v = fx.verifier

  return (
    // 外殼的 main 只有 40rem 寬；這頁要給海報截圖，往兩邊撐開到內容區寬度（最寬 1320px），置中在 main 上。
    <div className="relative left-1/2 flex w-[calc(100vw_-_32px)] -translate-x-1/2 flex-col gap-6 pb-10 text-(--gc-fg) lg:w-[min(1320px,calc(100vw_-_var(--gc-rail-w)_-_48px))]">
      {/* 頁首 */}
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-(--gc-border) pb-5">
        <div>
          <p className="font-num text-sm font-semibold uppercase tracking-[0.2em] text-(--gc-accent)">{t.eyebrow}</p>
          <h1 className="font-num text-4xl font-bold leading-tight">{t.title}</h1>
          <p className="mt-1 text-sm text-(--gc-muted)">
            {t.subtitle} <span className="font-mono text-xs">{fx.job_id}</span>
          </p>
        </div>
        <dl className="flex gap-2">
          <Stat value={String(fx.reps_counted)} label={t.s_reps} />
          <Stat value={`${(fx.total_ms / 1000).toFixed(1)} s`} label={t.s_total} />
          <Stat value={String(fx.calls.length)} label={t.s_mcp} accent />
          <Stat value={String(nFail)} label={t.s_failed} tone={nFail ? 'fail' : 'ok'} />
          <Stat value={`$${cost.toFixed(4)}`} label={t.s_cost} />
        </dl>
      </header>

      <Flow />

      <Timeline />

      {/* Verifier 細節 */}
      <section className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <SentenceList title={t.blocked_title} tone="fail" items={v.blocked} reason={t.reason_rule_model_disagree} lang={lang} />
        <SentenceList title={t.passed_title} tone="ok" items={v.passed} lang={lang} />
      </section>

      <p className="text-xs text-(--gc-muted)">{t.footer}</p>
    </div>
  )
}

function Stat({ value, label, accent, tone }: { value: string; label: string; accent?: boolean; tone?: 'ok' | 'fail' }) {
  const color = tone === 'ok' ? 'text-(--gc-ok)' : tone === 'fail' ? 'text-(--gc-fix)' : accent ? 'text-(--gc-accent)' : ''
  return (
    <div className="min-w-[104px] rounded-lg border border-(--gc-border) bg-(--gc-panel) px-4 py-2">
      <dd className={`font-num text-3xl font-bold leading-none ${color}`}>{value}</dd>
      <dt className="mt-1 text-xs text-(--gc-muted)">{label}</dt>
    </div>
  )
}

/** 流程圖：背景一條 MCP 主 server，上面 5 格主流程，下面 3 格共用查詢。 */
function Flow() {
  const t = useStrings(strings)
  const vis = byNs('vision')
  const jd = byNs('judge')
  const co = byNs('coach')
  const v = fx.verifier
  return (
    <section className="relative overflow-hidden rounded-2xl border border-(--gc-border) bg-(--gc-rail) p-6">
      <div className="grid grid-cols-[1fr_auto_1fr_auto_1.25fr_auto_1.25fr_auto_1.2fr] items-stretch gap-2">
        <Box title={t.box_camera} sub={t.box_camera_sub} color="#94a3b8">
          <Metric big={dur(stageMs('ingest') + stageMs('upload'))} small={t.no_mcp} muted />
        </Box>
        <Arrow />
        <Box title={t.box_vision} sub={t.box_vision_sub} color={NS_COLOR.vision} mcp>
          <Metric big={`${vis.n}`} unit={t.calls} small={`${t.each} ${dur(vis.median)}`} />
        </Box>
        <Arrow />
        <Box title={t.box_judge} sub={t.box_judge_sub} color={NS_COLOR.judge} mcp>
          <Metric big={`${jd.n}`} unit={t.calls} small={`${t.median} ${dur(jd.median)} · ${t.parallel} · ${t.stage} ${dur(stageMs('judge'))}`} />
          <ModelTag label={t.model} model={fx.judge_model} />
        </Box>
        <Arrow />
        <Box title={t.box_coach} sub={t.box_coach_sub} color={NS_COLOR.coach} mcp>
          <Metric big={`${co.n}`} unit={t.calls} small={`${t.llm} ${dur(fx.llm_call.latency_ms)} · ${t.stage} ${dur(stageMs('coach'))}`} />
          <ModelTag label={t.llm} model={fx.llm_call.model} />
        </Box>
        <Arrow />
        <Box title={t.box_verifier} sub={t.box_verifier_sub} color={NS_COLOR.verifier} dashed>
          <Metric big={`${v.mcp_calls}`} unit={t.calls} small={`${t.stage} ${dur(v.ms)}`} />
          <div className="mt-2 flex gap-3 text-sm">
            <span className="text-(--gc-ok)">
              {t.passed} <b className="font-num text-xl">{v.passed.length}</b>
            </span>
            <span className="text-(--gc-fix)">
              {t.blocked} <b className="font-num text-xl">{v.blocked.length}</b>
            </span>
          </div>
          <p className="mt-1 text-[11px] text-(--gc-status-unknown)">{t.in_process}</p>
        </Box>
      </div>

      {/* MCP 主 server 背景帶 */}
      <div className="relative mt-5 rounded-xl border border-(--gc-accent)/40 bg-(--gc-accent)/8 px-5 py-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <span className="flex items-center gap-2 font-semibold text-(--gc-accent)">
            <Server className="size-4" aria-hidden />
            {t.mcp_band}
          </span>
          <span className="flex flex-wrap gap-1.5">
            {fx.namespaces.map((ns) => {
              const n = byNs(ns).n
              return (
                <span
                  key={ns}
                  className="rounded-md border px-2 py-0.5 font-mono text-xs"
                  style={{ borderColor: `${NS_COLOR[ns]}66`, color: NS_COLOR[ns] }}
                >
                  {ns} <b className="text-(--gc-fg)">×{n}</b>
                </span>
              )
            })}
          </span>
        </div>
        <p className="mt-1 text-xs text-(--gc-muted)">{t.mcp_band_note}</p>
      </div>

      {/* 共用查詢 */}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <span className="text-xs font-semibold uppercase tracking-wider text-(--gc-muted)">{t.side_title}</span>
        {(['profile', 'standards', 'session'] as const).map((ns) => {
          const s = byNs(ns)
          return (
            <div key={ns} className="flex items-baseline gap-2 rounded-lg border border-(--gc-border) bg-(--gc-panel) px-3 py-1.5">
              <span className="text-sm font-semibold" style={{ color: NS_COLOR[ns] }}>
                {t[`box_${ns}`]}
              </span>
              <span className="font-num text-xl font-bold">{s.n}</span>
              <span className="text-xs text-(--gc-muted)">
                {t.calls} · {t.median} {dur(s.median)}
              </span>
            </div>
          )
        })}
      </div>
    </section>
  )
}

function Box({ title, sub, color, mcp, dashed, children }: { title: string; sub: string; color: string; mcp?: boolean; dashed?: boolean; children: ReactNode }) {
  return (
    <div
      className={`relative flex flex-col rounded-xl border-2 bg-(--gc-panel) p-4 ${dashed ? 'border-dashed' : ''}`}
      style={{ borderColor: dashed ? `${color}88` : mcp ? color : 'rgb(255 255 255 / 0.15)' }}
    >
      <h3 className="font-num text-2xl font-bold leading-none" style={{ color }}>
        {title}
      </h3>
      <p className="mb-3 mt-1 text-xs text-(--gc-muted)">{sub}</p>
      {children}
      {/* 往下接到 MCP 帶的線：經 MCP 的格才畫 */}
      {mcp && <span aria-hidden className="absolute -bottom-[22px] left-1/2 h-[20px] w-0.5 -translate-x-1/2" style={{ background: color }} />}
    </div>
  )
}

function Metric({ big, unit, small, muted }: { big: string; unit?: string; small: string; muted?: boolean }) {
  return (
    <div>
      <p className={`font-num text-4xl font-bold leading-none ${muted ? 'text-(--gc-muted)' : ''}`}>
        {big}
        {unit && <span className="ml-1.5 text-base font-medium text-(--gc-muted)">{unit}</span>}
      </p>
      <p className="mt-1 text-xs text-(--gc-muted)">{small}</p>
    </div>
  )
}

function ModelTag({ label, model }: { label: string; model: string }) {
  return (
    <p className="mt-2 rounded-md bg-black/30 px-2 py-1 text-[11px] leading-snug">
      <span className="text-(--gc-muted)">{label} </span>
      <span className="whitespace-nowrap font-mono">{shortModel(model)}</span>
    </p>
  )
}

function Arrow() {
  return (
    <div className="flex items-center text-(--gc-muted)" aria-hidden>
      <ArrowRight className="size-5" />
    </div>
  )
}

type Row = {
  key: string
  t: number
  agent: string
  ns: string
  call: ReactNode
  model?: string
  ms: number
  result: ReactNode
  fail: boolean
  dashed?: boolean
  /** 有填才能展開（點整列） */
  detail?: ReactNode
}

function Timeline() {
  const t = useStrings(strings)
  const lang = useLang()
  const rows: Row[] = fx.calls.map((c, i) => ({
    key: c.namespace === 'judge' && c.rep !== undefined ? `judge-r${c.rep}` : `c${i}`,
    t: c.t_start_s,
    agent: AGENT[c.namespace] ?? c.namespace,
    ns: c.namespace,
    call: (
      <>
        <span className="font-mono">{c.name}</span>
        {c.rep !== undefined && <span className="ml-1.5 text-(--gc-muted)">（{fill(t.rep_n, { n: c.rep })}）</span>}
        <span className="ml-2 rounded bg-white/5 px-1.5 py-px text-[10px] uppercase text-(--gc-muted)">{c.kind}</span>
        <span className="ml-2 text-[11px] text-(--gc-muted)">{fill(t.called_by, { step: lang === 'zh' ? (STEP_ZH[c.step_id] ?? c.step_name) : c.step_name })}</span>
      </>
    ),
    model: c.model,
    ms: c.ms,
    result: <OkMark ok={!failed(c)} label={`${failed(c) ? t.failed : t.ok}${c.answers ? ` · ${fill(t.answers_n, { n: c.answers.length })}` : ''}`} />,
    fail: failed(c),
    detail: c.answers ? <JudgeDetail c={c} /> : undefined,
  }))
  const L = fx.llm_call
  rows.push({
    key: 'llm',
    t: L.t_start_s,
    agent: 'Coach agent',
    ns: 'coach',
    call: <span className="italic text-(--gc-muted)">{t.llm_row}</span>,
    model: L.model,
    ms: L.latency_ms,
    result: <OkMark ok={!L.error} label={fill(t.llm_result, { in: L.prompt_tokens, out: L.completion_tokens })} />,
    fail: !!L.error,
    dashed: true,
    detail: <LlmDetail />,
  })
  const v = fx.verifier
  rows.push({
    key: 'ver',
    t: v.t_start_s,
    agent: 'Verifier',
    ns: 'verifier',
    call: (
      <>
        <span className="italic text-(--gc-muted)">{t.verifier_row}</span>
        <span className="ml-2 text-[11px] text-(--gc-status-unknown)">{t.in_process}</span>
      </>
    ),
    ms: v.ms,
    result: (
      <span className="text-sm">
        <span className="text-(--gc-ok)">
          {t.passed} {v.passed.length}
        </span>
        {' · '}
        <span className="text-(--gc-fix)">
          {t.blocked} {v.blocked.length}
        </span>
        <span className="ml-2 font-mono text-[11px] text-(--gc-muted)">{v.blocked.map((s) => s.reason_code).filter((x, i, a) => x && a.indexOf(x) === i).join(', ')}</span>
      </span>
    ),
    fail: false,
    dashed: true,
  })
  rows.sort((a, b) => a.t - b.t || a.ms - b.ms)
  // 預設展開哪幾列：網址 ?open=judge-r3,llm（截圖用）；點整列切換。
  const [open, setOpen] = useState<Set<string>>(() => new Set((new URLSearchParams(window.location.search).get('open') ?? '').split(',').filter(Boolean)))
  const toggle = (key: string) =>
    setOpen((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  return (
    <section className="rounded-2xl border border-(--gc-border) bg-(--gc-panel)/60">
      <div className="flex flex-wrap items-baseline justify-between gap-3 border-b border-(--gc-border) px-5 py-3">
        <h2 className="font-num text-2xl font-bold">{t.log_title}</h2>
        <div className="flex items-center gap-4 text-xs text-(--gc-muted)">
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-(--gc-ok)" />
            {t.legend_ok}
          </span>
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-(--gc-fix)" />
            {t.legend_fail}
          </span>
          <span className="text-(--gc-ok)">{t.legend_none}</span>
        </div>
      </div>
      <p className="px-5 pt-2 text-xs text-(--gc-muted)">{t.log_note}</p>
      <table className="w-full border-separate border-spacing-0 text-sm">
        <thead>
          <tr className="text-left text-xs text-(--gc-muted)">
            <th className="w-[96px] py-2 pl-8 pr-2 font-medium">{t.col_t}</th>
            <th className="w-[130px] px-2 py-2 font-medium">{t.col_agent}</th>
            <th className="px-2 py-2 font-medium">{t.col_call}</th>
            <th className="w-[230px] px-2 py-2 font-medium">{t.col_model}</th>
            <th className="w-[80px] px-2 py-2 text-right font-medium">{t.col_ms}</th>
            <th className="w-[300px] px-5 py-2 font-medium">{t.col_result}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const isOpen = open.has(r.key)
            const cell = 'border-t border-(--gc-border) px-2 py-1.5 align-middle'
            return (
              <Fragment key={r.key}>
                <tr
                  data-row={r.key}
                  onClick={r.detail ? () => toggle(r.key) : undefined}
                  className={`${r.fail ? 'bg-(--gc-status-fix-bg)' : isOpen ? 'bg-white/[0.06]' : r.dashed ? 'bg-white/[0.025]' : ''} ${r.detail ? 'cursor-pointer hover:bg-white/[0.05]' : ''}`}
                >
                  <td className={`${cell} pl-3 font-num text-base tabular-nums text-(--gc-muted)`}>
                    <span className="flex items-center gap-1">
                      {r.detail ? (
                        <button
                          type="button"
                          aria-expanded={isOpen}
                          aria-label={t.expand}
                          onClick={(e) => {
                            e.stopPropagation()
                            toggle(r.key)
                          }}
                          className="rounded text-(--gc-accent)"
                        >
                          {isOpen ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
                        </button>
                      ) : (
                        <span className="inline-block w-4" />
                      )}
                      +{r.t.toFixed(1)} s
                    </span>
                  </td>
                  <td className={cell}>
                    <span className="flex items-center gap-2 font-semibold" style={{ color: NS_COLOR[r.ns] }}>
                      <span className="size-2 shrink-0 rounded-full" style={{ background: NS_COLOR[r.ns] }} />
                      {r.agent}
                    </span>
                  </td>
                  <td className={`${cell} whitespace-nowrap`}>{r.call}</td>
                  <td className={`${cell} font-mono text-xs text-(--gc-muted)`}>{r.model ? shortModel(r.model) : '—'}</td>
                  <td className={`${cell} text-right font-num text-base tabular-nums`}>{dur(r.ms)}</td>
                  <td className={`${cell} pr-5 pl-5`}>{r.result}</td>
                </tr>
                {r.detail && isOpen && (
                  <tr>
                    <td colSpan={6} className="px-5 pb-3 pt-1" style={{ background: 'rgb(255 255 255 / 0.06)' }}>
                      <div className="rounded-xl border-l-4 bg-black/30 px-4 py-3" style={{ borderColor: NS_COLOR[r.ns] }}>
                        {r.detail}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

function OkMark({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span className={`flex items-center gap-1.5 text-sm ${ok ? 'text-(--gc-ok)' : 'text-(--gc-fix)'}`}>
      {ok ? <CircleCheck className="size-4" aria-hidden /> : <CircleAlert className="size-4" aria-hidden />}
      {label}
    </span>
  )
}

function Kv({ k, v, mono }: { k: string; v: ReactNode; mono?: boolean }) {
  return (
    <div className="flex flex-col">
      <span className="text-[11px] uppercase tracking-wide text-(--gc-muted)">{k}</span>
      <span className={`text-sm text-(--gc-fg) ${mono ? 'font-mono' : 'font-num text-lg leading-tight'}`}>{v}</span>
    </div>
  )
}

/** 展開一次 judge_ask_rep：MCP 呼叫、模型、耗時、花費，和 6 題的回答與機率。 */
function JudgeDetail({ c }: { c: Call }) {
  const t = useStrings(strings)
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-x-8 gap-y-2">
        <Kv k={t.d_tool} v={`${c.name} · ${fill(t.rep_n, { n: c.rep ?? '' })}`} mono />
        <Kv k={t.d_model} v={c.model ?? '—'} mono />
        <Kv k={t.d_mcp_ms} v={dur(c.ms)} />
        {c.model_latency_ms !== undefined && <Kv k={t.d_model_ms} v={dur(c.model_latency_ms)} />}
        {c.cost_usd !== undefined && <Kv k={t.d_cost} v={`$${c.cost_usd.toFixed(5)}`} />}
        <Kv k={t.d_outcome} v={<span className={failed(c) ? 'text-(--gc-fix)' : 'text-(--gc-ok)'}>{c.outcome ?? (c.ok ? 'ok' : 'error')}</span>} />
      </div>
      <p className="text-xs text-(--gc-muted)">{t.d_answers}</p>
      <div className="grid grid-cols-6 gap-2">
        {(c.answers ?? []).map((a) => (
          <div key={a.q} className="rounded-lg border border-(--gc-border) bg-(--gc-panel) px-3 py-2">
            <p className="truncate font-mono text-[11px] text-(--gc-muted)">{a.q}</p>
            <p className={`font-num text-xl font-bold leading-tight ${a.choice === null ? 'text-(--gc-muted)' : ''}`}>{a.choice ?? t.not_judgeable}</p>
            {a.p !== null ? (
              <div className="mt-1 flex items-center gap-2">
                <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-white/10">
                  <span className="block h-full rounded-full" style={{ width: `${Math.round(a.p * 100)}%`, background: NS_COLOR.judge }} />
                </span>
                <span className="font-num text-sm tabular-nums">{a.p.toFixed(2)}</span>
              </div>
            ) : (
              <p className="mt-1 text-[11px] text-(--gc-muted)">{t.d_not_asked}</p>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}

/** 展開 Coach 的語言模型呼叫（OpenRouter，不經 MCP）。 */
function LlmDetail() {
  const t = useStrings(strings)
  const L = fx.llm_call
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-x-8 gap-y-2">
        <Kv k={t.d_model} v={L.model} mono />
        <Kv k={t.d_provider} v={L.provider} mono />
        <Kv k={t.d_model_ms} v={dur(L.latency_ms)} />
        <Kv k={t.d_tokens} v={`${L.prompt_tokens} → ${L.completion_tokens}`} />
        <Kv k={t.d_cost} v={`$${L.cost_usd.toFixed(5)}`} />
        <Kv k={t.d_finish} v={L.finish_reason} mono />
        <Kv k={t.d_schema} v={<span className={L.schema_ok ? 'text-(--gc-ok)' : 'text-(--gc-fix)'}>{L.schema_ok ? 'ok' : 'fail'}</span>} />
        <Kv k={t.d_prompt} v={L.prompt_ref} mono />
        <Kv k={t.d_fallback} v={L.fallback_from ?? t.d_none} mono />
      </div>
      <p className="text-xs text-(--gc-muted)">{t.d_llm_note}</p>
    </div>
  )
}

function SentenceList({ title, tone, items, reason, lang }: { title: string; tone: 'ok' | 'fail'; items: Sentence[]; reason?: string; lang: string }) {
  const color = tone === 'ok' ? 'var(--gc-ok)' : 'var(--gc-fix)'
  return (
    <div className="rounded-2xl border border-(--gc-border) bg-(--gc-panel)/60 p-5">
      <h3 className="mb-1 flex items-center gap-2 font-num text-xl font-bold" style={{ color }}>
        {tone === 'ok' ? <CircleCheck className="size-5" aria-hidden /> : <CircleAlert className="size-5" aria-hidden />}
        Verifier · {title} <span className="text-(--gc-fg)">{items.length}</span>
      </h3>
      {reason && <p className="mb-3 text-xs text-(--gc-muted)">{reason}</p>}
      <ul className="flex flex-col gap-2">
        {items.map((s) => (
          <li key={s.id} className="rounded-lg border-l-4 bg-black/20 px-3 py-2" style={{ borderColor: color }}>
            <p className="text-sm" lang={lang === 'zh' ? 'zh-Hant' : undefined}>
              {s.text}
            </p>
            <p className="mt-0.5 font-mono text-[11px] text-(--gc-muted)">
              {s.id} · {s.type}
              {s.rule_id ? ` · ${s.rule_id}` : ''} · {s.status}
              {s.reason_code ? ` · ${s.reason_code}` : ''} · check={s.check}
            </p>
          </li>
        ))}
      </ul>
    </div>
  )
}
