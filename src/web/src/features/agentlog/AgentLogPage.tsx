import { ArrowRight, ChevronDown, ChevronRight, CircleAlert, CircleCheck, CircleMinus, Server } from 'lucide-react'
import { Fragment, useState, type ReactNode } from 'react'
import { useParams, useSearchParams } from 'react-router'
import { ApiError } from '@/lib/api/errors'
import { useLang, useStrings } from '@/lib/i18n'
import {
  type Call,
  type Data,
  type JudgeCall,
  OTHER_MAX,
  answerState,
  answersCount,
  clock,
  costKnown,
  elapsed,
  failures,
  flowCounts,
  judgeFor,
  judgeModel,
  llmFailed,
  llmFor,
  mean,
  noQuestionBank,
  noReply,
  notAsked,
  nsStats,
  stageMs,
  stageSkipped,
  summary,
  timeline,
  viewNotAsked,
} from './stats'
import strings from './strings'
import { type Refresh, useAgentLog } from './useAgentLog'

/**
 * Agent 流程紀錄（ROY-787）：一個工作從鏡頭／影片 → Vision → Judge agent → Coach agent → Verifier，
 * 每一次 MCP 呼叫都列出來。資料是 `GET /api/jobs/{job_id}/mcp/calls`（mock 模式讀合約範例，12/13 真跑的一組）。
 * 照實畫：Verifier 經 MCP 的次數是幾次就寫幾次（ROY-788 前是 0，旁邊標「程式內查核」）。
 * 即時那組（/agent-log/web-<set_key>，ROY-781）：稽核的列（每一下 Judge、Verifier 各一列），標題寫即時，
 * 每 2 秒自動更新（useAgentLog）；一般工作讀一次，行為不變。ROY-792：時間軸照 seq 排、時間標約略值（≈）；
 * 剛開還是 404 時也每 2 秒重讀；有決策模型的紀錄（judge_calls.jsonl）時 Judge 的列能展開、花費照實寫。
 * 不屬於任何工作的呼叫（/agent-log/other，ROY-789）：稽核 job_id 是 null 的最近幾列（例：存背景的 profile_save），
 * 只有標題、次數與時間軸（時間是本地時間、多一欄參數鍵名）；沒有流程圖、花費、幾下、全程，不自動更新。
 */

type T = Record<keyof (typeof strings)['en'], string>

const AGENT: Record<string, string> = {
  vision: 'Vision',
  judge: 'Judge agent',
  coach: 'Coach agent',
  verifier: 'Verifier',
  profile: 'Profile',
  standards: 'Standards',
  session: 'Session',
}
/** 進度事件的站名（step_id）中文；英文直接用代號。 */
const STEP_ZH: Record<string, string> = {
  profile: '讀個人檔',
  standards: '讀動作標準',
  pose: '分析影片',
  judge: '問決策模型',
  rest: '休息建議',
  coach: 'Coach',
  verify: '查核',
  persist: '存報告',
  live_rep: '即時每一下',
}
const NS_COLOR: Record<string, string> = {
  vision: 'var(--gc-mark-3)',
  judge: 'var(--gc-mark-1)',
  coach: 'var(--gc-mark-2)',
  verifier: 'var(--gc-ok)',
  profile: 'var(--gc-accent)',
  standards: 'var(--gc-accent)',
  session: 'var(--gc-accent)',
}
const nsColor = (ns: string) => NS_COLOR[ns] ?? 'var(--gc-status-unknown)'

function dur(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`
}
/** 「整站 3.7 s」；被跳過的站（ms 是 0）寫「整站 略過」，不寫 0 ms（ROY-785 沒有題庫時決策模型那站，ROY-798）。 */
function stageText(data: Data, id: string, t: T): string {
  return `${t.stage} ${stageSkipped(data, id) ? t.stage_skipped : dur(stageMs(data, id))}`
}
function fill(tpl: string, vars: Record<string, string | number>): string {
  return tpl.replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k] ?? ''))
}
/** 模型代號後面的日期版本（-20261111）不寫，畫面短一點；細節裡寫全名。 */
const shortModel = (m: string) => m.replace(/-\d{8}$/, '')

export default function AgentLogPage() {
  const t = useStrings(strings)
  const { jobId = '' } = useParams()
  const { data, error, loading, reload, live, other, refresh, pause, resume } = useAgentLog(jobId)

  return (
    // 外殼的 main 只有 40rem 寬；這頁有流程圖和寬表格，寬螢幕往兩邊撐開到內容區寬度（最寬 1320px），置中在 main 上。
    <div
      data-testid="agent-log"
      data-state={loading ? 'loading' : error ? 'error' : 'ready'}
      className="relative left-1/2 flex w-[calc(100vw_-_32px)] -translate-x-1/2 flex-col gap-6 pb-10 text-(--gc-fg) lg:w-[min(1320px,calc(100vw_-_var(--gc-rail-w)_-_48px))]"
    >
      {loading && <p className="text-(--gc-muted)">{t.loading}</p>}
      {error && (
        <div className="flex flex-col items-start gap-3">
          <p>{error instanceof ApiError && error.status === 404 ? (live ? t.not_found_live : t.not_found) : t.unavailable}</p>
          {/* 即時那組剛開（404）也每 2 秒重讀（ROY-792）：寫明在等、可以暫停；停了按「再試一次」 */}
          <AutoRefresh state={refresh} onPause={pause} onResume={resume} t={t} />
          <button type="button" onClick={reload} className="rounded-md border border-(--gc-border) px-3 py-1.5 text-sm">
            {t.retry}
          </button>
        </div>
      )}
      {data &&
        (other ? (
          <OtherLog data={data} t={t} />
        ) : (
          <Log data={data} t={t} live={live} refresh={<AutoRefresh state={refresh} onPause={pause} onResume={resume} t={t} />} />
        ))}
    </div>
  )
}

function Log({ data, t, live, refresh }: { data: Data; t: T; live: boolean; refresh: ReactNode }) {
  const s = summary(data)
  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-(--gc-border) pb-5">
        <div>
          <p className="font-num text-sm font-semibold uppercase tracking-[0.2em] text-(--gc-accent)">{t.eyebrow}</p>
          <h1 className="font-num text-3xl font-bold leading-tight lg:text-4xl">{live ? t.title_live : t.title}</h1>
          <p className="mt-1 text-sm text-(--gc-muted)">
            {live ? t.subtitle_live : t.subtitle} <span className="break-all font-mono text-xs">{data.job_id}</span>
          </p>
          {refresh}
        </div>
        <dl className="flex flex-wrap gap-2" data-testid="agent-log-summary">
          {s.reps !== null && <Stat value={String(s.reps)} label={t.s_reps} />}
          {s.totalMs !== null && <Stat value={`${(s.totalMs / 1000).toFixed(1)} s`} label={t.s_total} />}
          <Stat value={String(s.mcp)} label={t.s_mcp} accent testId="summary-mcp" />
          <Stat value={String(s.failed)} label={t.s_failed} tone={s.failed ? 'fail' : 'ok'} testId="summary-failed" />
          {/* 即時那組沒有決策模型的花費紀錄時算不出來：不寫 $0；有紀錄（judge_calls.jsonl）就照實寫（ROY-792） */}
          {(!live || costKnown(data)) && <Stat value={`$${s.costUsd.toFixed(4)}`} label={t.s_cost} />}
        </dl>
      </header>
      <Flow data={data} t={t} live={live} />
      <Timeline data={data} t={t} failed={s.failed} live={live} />
      <Verifier data={data} t={t} live={live} />
      <p className="text-xs text-(--gc-muted)">{live ? t.footer_live : t.footer}</p>
    </>
  )
}

/** 不屬於任何工作的呼叫（ROY-789）：標題、MCP 次數與失敗數、時間軸。流程圖、Verifier、花費、幾下、全程對它沒意義，不畫。 */
function OtherLog({ data, t }: { data: Data; t: T }) {
  const s = summary(data)
  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-(--gc-border) pb-5">
        <div>
          <p className="font-num text-sm font-semibold uppercase tracking-[0.2em] text-(--gc-accent)">{t.eyebrow}</p>
          <h1 className="font-num text-3xl font-bold leading-tight lg:text-4xl">{t.title_other}</h1>
          <p className="mt-1 text-sm text-(--gc-muted)">{fill(t.subtitle_other, { n: OTHER_MAX })}</p>
        </div>
        <dl className="flex flex-wrap gap-2" data-testid="agent-log-summary">
          <Stat value={String(s.mcp)} label={t.s_mcp} accent testId="summary-mcp" />
          <Stat value={String(s.failed)} label={t.s_failed} tone={s.failed ? 'fail' : 'ok'} testId="summary-failed" />
        </dl>
      </header>
      {data.calls.length ? (
        <Timeline data={data} t={t} failed={s.failed} live={false} other />
      ) : (
        <p className="rounded-2xl border border-(--gc-border) bg-(--gc-panel)/60 p-5 text-sm text-(--gc-muted)" data-testid="other-empty">
          {t.empty_other}
        </p>
      )}
      <p className="text-xs text-(--gc-muted)">{t.footer_other}</p>
    </>
  )
}

function Stat({ value, label, accent, tone, testId }: { value: string; label: string; accent?: boolean; tone?: 'ok' | 'fail'; testId?: string }) {
  const color = tone === 'ok' ? 'text-(--gc-ok)' : tone === 'fail' ? 'text-(--gc-fix)' : accent ? 'text-(--gc-accent)' : ''
  return (
    <div className="min-w-[92px] rounded-lg border border-(--gc-border) bg-(--gc-panel) px-4 py-2" data-testid={testId}>
      <dd className={`font-num text-3xl font-bold leading-none ${color}`}>{value}</dd>
      <dt className="mt-1 text-xs text-(--gc-muted)">{label}</dt>
    </div>
  )
}

/** 即時那組的自動更新：每 2 秒（綠點）、暫停或 30 秒沒有新列停了（灰點），一個按鈕切換。一般工作不顯示。
 * 即時那組還是 404（剛開）時也顯示在「還沒有呼叫」下面（ROY-792）。 */
function AutoRefresh({ state, onPause, onResume, t }: { state: Refresh; onPause: () => void; onResume: () => void; t: T }) {
  if (state === 'off') return null
  const on = state === 'on'
  return (
    <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-(--gc-muted)" data-testid="auto-refresh" data-refresh={state}>
      <span className="flex items-center gap-1.5" role="status">
        <span className={`size-2 rounded-full ${on ? 'bg-(--gc-ok) motion-safe:animate-pulse' : 'bg-(--gc-status-unknown)'}`} aria-hidden />
        {on ? t.refresh_on : state === 'paused' ? t.refresh_paused : t.refresh_idle}
      </span>
      <button type="button" onClick={on ? onPause : onResume} className="rounded-md border border-(--gc-border) px-2.5 py-1 text-(--gc-fg)">
        {on ? t.refresh_pause : t.refresh_resume}
      </button>
    </div>
  )
}

/** 流程圖：主線 5 格，下面一條 MCP 主 server，再下面是共用查詢的小格。 */
function Flow({ data, t, live }: { data: Data; t: T; live: boolean }) {
  const counts = flowCounts(data)
  const vis = nsStats(data, 'vision')
  const jd = nsStats(data, 'judge')
  const co = nsStats(data, 'coach')
  const vf = nsStats(data, 'verifier')
  const coachLlm = data.llm.filter((l) => l.role === 'coach')
  const jModel = judgeModel(data)
  const v = data.verifier
  const camera = [stageMs(data, 'upload'), stageMs(data, 'ingest')].filter((x): x is number => x !== null)
  return (
    <section className="relative overflow-hidden rounded-2xl border border-(--gc-border) bg-(--gc-rail) p-4 lg:p-6" data-testid="flow">
      <div className="grid grid-cols-1 items-stretch gap-2 lg:grid-cols-[1fr_auto_1fr_auto_1.25fr_auto_1.25fr_auto_1.2fr]">
        <Box title={t.box_camera} sub={live ? t.box_camera_live_sub : t.box_camera_sub} color="var(--gc-status-unknown)">
          <Metric big={camera.length ? dur(camera.reduce((a, b) => a + b, 0)) : '—'} small={t.no_mcp} muted />
        </Box>
        <Arrow />
        <Box ns="vision" count={counts.vision} title={t.box_vision} sub={t.box_vision_sub} mcp>
          <Metric big={String(counts.vision)} unit={t.calls} small={`${t.mean} ${dur(vis.mean)}`} />
        </Box>
        <Arrow />
        <Box ns="judge" count={counts.judge} title={t.box_judge} sub={t.box_judge_sub} mcp>
          {/* 跳過的站（ROY-785）沒有呼叫：不寫「平均 0 ms」，整站寫「略過」（ROY-798） */}
          <Metric big={String(counts.judge)} unit={t.calls} small={`${jd.n ? `${t.mean} ${dur(jd.mean)} · ` : ''}${stageText(data, 'judge', t)}`} />
          {jModel && <ModelTag label={t.model} model={jModel} />}
        </Box>
        <Arrow />
        <Box ns="coach" count={counts.coach} title={t.box_coach} sub={t.box_coach_sub} mcp>
          <Metric
            big={String(counts.coach)}
            unit={t.calls}
            small={[
              co.n ? `${t.mean} ${dur(co.mean)}` : null,
              coachLlm[0] ? `${t.llm} ${dur(mean(coachLlm.map((l) => l.latency_ms ?? 0)))}` : null,
              stageText(data, 'coach', t),
            ]
              .filter(Boolean)
              .join(' · ')}
          />
          {coachLlm[0] && <ModelTag label={t.llm} model={coachLlm[0].model} />}
        </Box>
        <Arrow />
        <Box ns="verifier" count={counts.verifier} title={t.box_verifier} sub={t.box_verifier_sub} dashed={counts.verifier === 0} mcp={counts.verifier > 0}>
          <Metric
            big={String(counts.verifier)}
            unit={t.calls}
            small={`${vf.n ? `${t.mean} ${dur(vf.mean)} · ` : ''}${t.stage} ${stageSkipped(data, 'verify') ? t.stage_skipped : dur(v?.ms)}`}
          />
          {v && (
            <div className="mt-2 flex gap-3 text-sm">
              <span className="text-(--gc-ok)">
                {t.passed} <b className="font-num text-xl">{v.passed}</b>
              </span>
              <span className="text-(--gc-fix)">
                {t.blocked} <b className="font-num text-xl">{v.blocked}</b>
              </span>
            </div>
          )}
          {counts.verifier === 0 && <p className="mt-1 text-[11px] text-(--gc-status-unknown)" data-testid="verifier-in-process">{t.in_process}</p>}
        </Box>
      </div>

      <div className="relative mt-5 rounded-xl border border-(--gc-accent)/40 bg-(--gc-accent)/8 px-5 py-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <span className="flex items-center gap-2 font-semibold text-(--gc-accent)">
            <Server className="size-4" aria-hidden />
            {fill(t.mcp_band, { n: data.namespaces.length })}
          </span>
          <span className="flex flex-wrap gap-1.5">
            {data.namespaces.map((ns) => (
              <span key={ns} className="rounded-md border px-2 py-0.5 font-mono text-xs" style={{ borderColor: nsColor(ns), color: nsColor(ns) }}>
                {ns} <b className="text-(--gc-fg)">×{data.calls.filter((c) => c.namespace === ns).length}</b>
              </span>
            ))}
          </span>
        </div>
        <p className="mt-1 text-xs text-(--gc-muted)">{t.mcp_band_note}</p>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <span className="text-xs font-semibold uppercase tracking-wider text-(--gc-muted)">{t.side_title}</span>
        {(['profile', 'standards', 'session'] as const).map((ns) => (
          <SideBox key={ns} ns={ns} label={t[`box_${ns}`]} n={counts[ns]} avg={nsStats(data, ns).mean} t={t} />
        ))}
        {counts.other > 0 && <SideBox ns="other" label={t.box_other} n={counts.other} avg={null} t={t} />}
      </div>
    </section>
  )
}

function SideBox({ ns, label, n, avg, t }: { ns: string; label: string; n: number; avg: number | null; t: T }) {
  return (
    <div data-flow-ns={ns} data-flow-count={n} className="flex items-baseline gap-2 rounded-lg border border-(--gc-border) bg-(--gc-panel) px-3 py-1.5">
      <span className="text-sm font-semibold" style={{ color: nsColor(ns) }}>
        {label}
      </span>
      <span className="font-num text-xl font-bold">{n}</span>
      <span className="text-xs text-(--gc-muted)">
        {t.calls}
        {avg !== null && n > 0 && ` · ${t.mean} ${dur(avg)}`}
      </span>
    </div>
  )
}

function Box({
  ns,
  count,
  title,
  sub,
  color,
  mcp,
  dashed,
  children,
}: {
  ns?: string
  count?: number
  title: string
  sub: string
  color?: string
  mcp?: boolean
  dashed?: boolean
  children: ReactNode
}) {
  const c = color ?? nsColor(ns ?? '')
  return (
    <div
      data-flow-ns={ns}
      data-flow-count={count}
      className={`relative flex flex-col rounded-xl border-2 bg-(--gc-panel) p-4 ${dashed ? 'border-dashed' : ''}`}
      style={{ borderColor: mcp || dashed ? c : 'rgb(255 255 255 / 0.15)' }}
    >
      <h2 className="font-num text-2xl font-bold leading-none" style={{ color: c }}>
        {title}
      </h2>
      <p className="mb-3 mt-1 text-xs text-(--gc-muted)">{sub}</p>
      {children}
      {/* 往下接到 MCP 主 server 的線：經 MCP 的格才畫（寬螢幕） */}
      {mcp && <span aria-hidden className="absolute -bottom-[22px] left-1/2 hidden h-[20px] w-0.5 -translate-x-1/2 lg:block" style={{ background: c }} />}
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
    <div className="hidden items-center text-(--gc-muted) lg:flex" aria-hidden>
      <ArrowRight className="size-5" />
    </div>
  )
}

function Timeline({ data, t, failed, live, other = false }: { data: Data; t: T; failed: number; live: boolean; other?: boolean }) {
  const lang = useLang()
  const judges = judgeFor(data)
  const llms = llmFor(data)
  const bads = failures(data)
  const rows = timeline(data)
  const skips = [...judges.values()].some(viewNotAsked)
  const noBank = [...judges.values()].some(noQuestionBank)
  // 預設展開哪幾列：網址 ?open=12,18（call.seq，截圖用）；點整列切換。
  const [params] = useSearchParams()
  const [open, setOpen] = useState<Set<number>>(
    () => new Set((params.get('open') ?? '').split(',').map(Number).filter((n) => Number.isInteger(n) && n > 0)),
  )
  const toggle = (seq: number) =>
    setOpen((prev) => {
      const next = new Set(prev)
      if (next.has(seq)) next.delete(seq)
      else next.add(seq)
      return next
    })

  return (
    <section className="rounded-2xl border border-(--gc-border) bg-(--gc-panel)/60" data-testid="timeline">
      <div className="flex flex-wrap items-baseline justify-between gap-3 border-b border-(--gc-border) px-5 py-3">
        <div className="flex flex-wrap items-baseline gap-3">
          <h2 className="font-num text-2xl font-bold">{t.log_title}</h2>
          <span className="text-xs text-(--gc-muted)" data-testid="timeline-count">
            {fill(other ? t.log_rows_other : t.log_rows, { n: rows.length })}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-xs text-(--gc-muted)">
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-(--gc-ok)" />
            {t.legend_ok}
          </span>
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-(--gc-fix)" />
            {t.legend_fail}
          </span>
          {skips && (
            <span className="flex items-center gap-1.5" data-testid="legend-skip">
              <span className="size-2.5 rounded-full bg-(--gc-status-unknown)" />
              {t.legend_skip}
            </span>
          )}
          {noBank && (
            <span className="flex items-center gap-1.5" data-testid="legend-no-bank">
              <span className="size-2.5 rounded-full bg-(--gc-status-unknown)" />
              {t.legend_no_bank}
            </span>
          )}
          <span className={failed ? 'text-(--gc-fix)' : 'text-(--gc-ok)'}>
            {failed ? fill(other ? t.legend_some_other : t.legend_some, { n: failed }) : other ? t.legend_none_other : t.legend_none}
          </span>
        </div>
      </div>
      <p className="px-5 pt-2 text-xs text-(--gc-muted)">{other ? t.log_note_other : live ? t.log_note_live : t.log_note}</p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[960px] border-separate border-spacing-0 text-sm">
          <thead>
            <tr className="text-left text-xs text-(--gc-muted)">
              <th scope="col" className="w-[96px] py-2 pl-8 pr-2 font-medium">{t.col_t}</th>
              <th scope="col" className="w-[130px] px-2 py-2 font-medium">{t.col_agent}</th>
              <th scope="col" className="px-2 py-2 font-medium">{t.col_call}</th>
              <th scope="col" className="w-[210px] px-2 py-2 font-medium">{other ? t.col_args : t.col_model}</th>
              <th scope="col" className="w-[80px] px-2 py-2 text-right font-medium">{t.col_ms}</th>
              <th scope="col" className="w-[260px] px-5 py-2 font-medium">{t.col_result}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => {
              const judge = judges.get(c.seq)
              const llm = llms.get(c.seq) ?? []
              const llmBad = llm.find(llmFailed)
              // 即時那組這一下沒有決策模型的紀錄、不屬於任何工作的列：Judge 的列不給展開（不寫「這一下沒有紀錄」誤導）
              const detail =
                c.namespace === 'judge' && c.rep !== null && (judge || (!live && !other)) ? (
                  <JudgeDetail call={c} judge={judge} t={t} />
                ) : llm.length ? (
                  <LlmDetail llm={llm} t={t} />
                ) : null
              const bad = bads.has(c.seq)
              // 這個視角不問模型（ROY-798）、動作沒有題庫（ROY-785）：中性色，不算失敗；MCP 回錯照樣是失敗
              const skip = !bad && judge !== undefined && notAsked(judge)
              const skipLabel = judge && noQuestionBank(judge) ? t.no_bank : t.view_not_asked
              const isOpen = open.has(c.seq)
              const cell = 'whitespace-nowrap border-t border-(--gc-border) px-2 py-1.5 align-middle'
              const step = c.step_id ? (lang === 'zh' ? (STEP_ZH[c.step_id] ?? c.step_id) : c.step_id) : null
              const model = judge?.model ?? llm[0]?.model
              return (
                <Fragment key={c.seq}>
                  <tr
                    data-row={c.seq}
                    data-ns={c.namespace}
                    data-failed={bad || undefined}
                    data-skipped={skip || undefined}
                    onClick={detail ? () => toggle(c.seq) : undefined}
                    className={`${bad ? 'bg-(--gc-status-fix-bg)' : isOpen ? 'bg-white/[0.06]' : ''} ${detail ? 'cursor-pointer hover:bg-white/[0.05]' : ''}`}
                  >
                    <td className={`${cell} pl-3 font-num text-base tabular-nums text-(--gc-muted)`}>
                      <span className="flex items-center gap-1">
                        {detail ? (
                          <button
                            type="button"
                            aria-expanded={isOpen}
                            aria-label={t.expand}
                            onClick={(e) => {
                              e.stopPropagation()
                              toggle(c.seq)
                            }}
                            className="rounded text-(--gc-accent)"
                          >
                            {isOpen ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
                          </button>
                        ) : (
                          <span className="inline-block w-4" />
                        )}
                        {other ? (
                          // 不屬於任何工作：沒有「從工作開始算」，寫本地時間（滑過看完整日期時間）
                          <time dateTime={c.ts} title={new Date(c.ts).toLocaleString()}>
                            {clock(c.ts)}
                          </time>
                        ) : (
                          // 即時那組的時間是從只記到秒的稽核推的：前面加 ≈（ROY-792）
                          elapsed(c.t_ms, live)
                        )}
                      </span>
                    </td>
                    <td className={cell}>
                      <span className="flex items-center gap-2 font-semibold" style={{ color: nsColor(c.namespace) }}>
                        <span className="size-2 shrink-0 rounded-full" style={{ background: nsColor(c.namespace) }} />
                        {AGENT[c.namespace] ?? c.namespace}
                      </span>
                    </td>
                    <td className={cell}>
                      <span className="font-mono">{c.name}</span>
                      {c.rep !== null && <span className="ml-1.5 text-(--gc-muted)">（{fill(t.rep_n, { n: c.rep })}）</span>}
                      <span className="ml-2 rounded bg-white/5 px-1.5 py-px text-[10px] uppercase text-(--gc-muted)">{c.kind}</span>
                      {step && <span className="ml-2 text-[11px] text-(--gc-muted)">{fill(t.called_by, { step })}</span>}
                    </td>
                    {other ? (
                      <td className={`${cell} font-mono text-xs text-(--gc-muted)`} data-arg-keys>
                        {c.arg_keys.length ? c.arg_keys.join(', ') : '—'}
                      </td>
                    ) : (
                      <td className={`${cell} font-mono text-xs text-(--gc-muted)`}>{model ? shortModel(model) : '—'}</td>
                    )}
                    <td className={`${cell} text-right font-num text-base tabular-nums`}>{dur(c.ms)}</td>
                    <td className={`${cell} px-5`}>
                      <OkMark
                        tone={bad ? 'fail' : skip ? 'skip' : 'ok'}
                        label={[
                          !c.ok ? t.failed : skip ? skipLabel : judge && judge.outcome !== 'ok' ? judge.outcome : llmBad ? null : t.ok,
                          // 問了模型但沒拿到回應（逾時、出錯）：不寫「N 題答案」（ROY-795）；這個視角不問模型、動作沒有題庫：只寫那一句（ROY-798、ROY-785）
                          // N 是這一下實際問的題數（照 question_ids；舊紀錄照 answers 的筆數，ROY-807）
                          judge && !notAsked(judge) ? (noReply(judge) ? t.no_reply : fill(t.answers_n, { n: answersCount(judge) })) : null,
                          llmBad
                            ? llmBad.ok
                              ? fill(t.llm_fallback, { from: llmBad.fallback_from ?? '' })
                              : t.llm_failed
                            : llm[0]
                              ? fill(t.llm_after, { s: dur(llm[0].latency_ms) })
                              : null,
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      />
                    </td>
                  </tr>
                  {detail && isOpen && (
                    <tr data-detail={c.seq}>
                      <td colSpan={6} className="bg-white/[0.06] px-5 pb-3 pt-1">
                        <div className="rounded-xl border-l-4 bg-black/30 px-4 py-3" style={{ borderColor: nsColor(c.namespace) }}>
                          {detail}
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

/** 結果欄：成功（綠）、失敗（紅）、照設計沒問模型（這個視角不問、動作沒有題庫：中性灰，不算失敗，ROY-798、ROY-785）。 */
function OkMark({ tone, label }: { tone: 'ok' | 'fail' | 'skip'; label: string }) {
  const Icon = tone === 'ok' ? CircleCheck : tone === 'fail' ? CircleAlert : CircleMinus
  const color = tone === 'ok' ? 'text-(--gc-ok)' : tone === 'fail' ? 'text-(--gc-fix)' : 'text-(--gc-status-unknown)'
  return (
    <span className={`flex items-center gap-1.5 text-sm ${color}`} data-tone={tone}>
      <Icon className="size-4 shrink-0" aria-hidden />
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

/** 展開一次 judge_ask_rep：MCP 呼叫、決策模型、耗時、花費，和每題的回答與機率。 */
function JudgeDetail({ call, judge, t }: { call: Call; judge: JudgeCall | undefined; t: T }) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-x-8 gap-y-2">
        <Kv k={t.d_tool} v={`${call.name} · ${fill(t.rep_n, { n: call.rep ?? '' })}`} mono />
        {judge && <Kv k={t.d_model} v={judge.model ?? '—'} mono />}
        <Kv k={t.d_mcp_ms} v={dur(call.ms)} />
        {judge && <Kv k={t.d_model_ms} v={dur(judge.latency_ms)} />}
        {judge?.cost_usd != null && <Kv k={t.d_cost} v={`$${judge.cost_usd.toFixed(5)}`} />}
        {judge && (
          <Kv
            k={t.d_outcome}
            v={
              <span className={judge.outcome === 'ok' ? 'text-(--gc-ok)' : notAsked(judge) ? 'text-(--gc-status-unknown)' : 'text-(--gc-fix)'}>
                {[judge.outcome, judge.error_type].filter(Boolean).join(' · ')}
              </span>
            }
          />
        )}
      </div>
      {judge && noQuestionBank(judge) ? (
        // 動作沒有題庫（ROY-785）：沒問模型、沒有題，不畫空的答案格
        <p className="text-xs text-(--gc-muted)" data-testid="judge-no-bank">
          {t.no_bank}
        </p>
      ) : judge ? (
        <>
          <p className="text-xs text-(--gc-muted)">{t.d_answers}</p>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
            {judge.answers.map((a) => {
              // 有問有答、問了沒回、有問但沒有機率、這個視角不問：照寫入端記的 question_ids 分（ROY-798）
              const state = answerState(judge, a)
              return (
                <div key={a.question_id} data-answer={a.question_id} data-answer-state={state} className="rounded-lg border border-(--gc-border) bg-(--gc-panel) px-3 py-2">
                  <p className="truncate font-mono text-[11px] text-(--gc-muted)">{a.question_id}</p>
                  <p className={`font-num text-xl font-bold leading-tight ${a.choice === null ? 'text-(--gc-muted)' : ''}`}>
                    {a.choice ?? (state === 'no_reply' ? '—' : t.not_judgeable)}
                  </p>
                  {a.probability !== null ? (
                    <div className="mt-1 flex items-center gap-2">
                      <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-white/10">
                        <span className="block h-full rounded-full" style={{ width: `${Math.round(a.probability * 100)}%`, background: NS_COLOR.judge }} />
                      </span>
                      <span className="font-num text-sm tabular-nums">{a.probability.toFixed(2)}</span>
                    </div>
                  ) : (
                    // 沒有機率：問了沒回（逾時、出錯，ROY-795）、模型有回但這題沒有機率、這個視角不問這題
                    <p className="mt-1 text-[11px] text-(--gc-muted)">
                      {state === 'no_reply' ? t.no_reply : state === 'not_asked' ? t.d_not_asked : t.d_no_answer}
                    </p>
                  )}
                </div>
              )
            })}
          </div>
        </>
      ) : (
        <p className="text-xs text-(--gc-muted)">{t.d_no_judge}</p>
      )}
    </div>
  )
}

/** 展開 Coach 取提示詞的那一列：接著的語言模型呼叫（OpenRouter，不經 MCP）。 */
function LlmDetail({ llm, t }: { llm: Data['llm']; t: T }) {
  return (
    <div className="flex flex-col gap-3">
      <p className="text-xs font-semibold text-(--gc-muted)">{t.d_llm_title}</p>
      {llm.map((l, i) => (
        <div key={i} className="flex flex-wrap gap-x-8 gap-y-2">
          <Kv k={t.d_model} v={l.model} mono />
          <Kv k={t.d_model_ms} v={dur(l.latency_ms)} />
          <Kv k={t.d_tokens} v={`${l.prompt_tokens ?? '—'} → ${l.completion_tokens ?? '—'}`} />
          {l.cost_usd !== null && <Kv k={t.d_cost} v={`$${l.cost_usd.toFixed(5)}`} />}
          <Kv k={t.d_finish} v={l.finish_reason ?? '—'} mono />
          <Kv
            k={t.d_schema}
            v={<span className={l.schema_ok === false ? 'text-(--gc-fix)' : 'text-(--gc-ok)'}>{l.schema_ok === null ? '—' : l.schema_ok ? 'ok' : 'fail'}</span>}
          />
          <Kv k={t.d_fallback} v={l.fallback_from ?? t.d_none} mono />
        </div>
      ))}
      <p className="text-xs text-(--gc-muted)">{t.d_llm_note}</p>
    </div>
  )
}

function Verifier({ data, t, live }: { data: Data; t: T; live: boolean }) {
  const v = data.verifier
  if (!v)
    return (
      <section className="rounded-2xl border border-(--gc-border) bg-(--gc-panel)/60 p-5" data-testid="verifier">
        <h2 className="font-num text-xl font-bold">{t.v_title}</h2>
        <p className="text-sm text-(--gc-muted)">{live ? t.v_live : t.v_no_report}</p>
      </section>
    )
  const lists = [
    { key: 'blocked', title: t.v_blocked, items: v.sentences.filter((s) => s.blocked), ok: false },
    { key: 'passed', title: t.v_passed, items: v.sentences.filter((s) => !s.blocked), ok: true },
  ]
  return (
    <section className="grid grid-cols-1 gap-4 lg:grid-cols-2" data-testid="verifier">
      {lists.map((l) => (
        <div key={l.key} data-verifier={l.key} className="rounded-2xl border border-(--gc-border) bg-(--gc-panel)/60 p-5">
          <h2 className={`mb-1 flex items-center gap-2 font-num text-xl font-bold ${l.ok ? 'text-(--gc-ok)' : 'text-(--gc-fix)'}`}>
            {l.ok ? <CircleCheck className="size-5" aria-hidden /> : <CircleAlert className="size-5" aria-hidden />}
            {t.v_title} · {l.title} <span className="text-(--gc-fg)">{l.items.length}</span>
          </h2>
          <p className="mb-3 text-[11px] text-(--gc-status-unknown)">
            {v.mcp_calls === 0 ? t.in_process : `${v.mcp_calls} ${t.calls}`}
            {!l.ok && v.reasons.length > 0 && ` · ${fill(t.v_reason, { codes: v.reasons.map((r) => `${r.reason_code} ×${r.count}`).join(', ') })}`}
          </p>
          {l.items.length === 0 && <p className="text-sm text-(--gc-muted)">{t.v_empty}</p>}
          <ul className="flex flex-col gap-2">
            {l.items.map((s) => (
              <li key={s.id} className="rounded-lg border-l-4 bg-black/20 px-3 py-2" style={{ borderColor: l.ok ? 'var(--gc-ok)' : 'var(--gc-fix)' }}>
                <p className="text-sm">{s.text}</p>
                <p className="mt-0.5 font-mono text-[11px] text-(--gc-muted)">
                  {[s.id, s.rule_id, s.status, s.reason_code, s.check && `check=${s.check}`].filter(Boolean).join(' · ')}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  )
}
