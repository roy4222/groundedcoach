import { ChevronRight } from 'lucide-react'
import { useSyncExternalStore } from 'react'
import { Link } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { History } from '@contracts/history'
import type { Report } from '@contracts/report'
import { PATHS, toPath } from '@/app/paths'
import { useSetting } from '@/app/user'
import { useGet } from '@/lib/api/useGet'
import { HTML_LANG, useLang, useStrings, type Lang } from '@/lib/i18n'
import { getCurrentLiveLog, lastLiveLog, liveLogJobId, subscribeLiveLog } from '@/lib/live/liveLog'
import strings from './strings'

type T = Record<keyof (typeof strings)['en'], string>
type Session = z.output<typeof History>['sessions'][number]
type Exercise = z.output<typeof Catalog>['exercises'][number]

/** 最近的分析列幾組 */
const RECENT = 5
const CARD = 'block rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)'
const H2 = 'mb-(--gc-space-2) text-(length:--gc-text-sm) font-semibold uppercase tracking-wide text-(--gc-muted)'
const LINK = 'font-semibold text-(--gc-accent) hover:underline'

const fill = (s: string, vars: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (m, k: string) => String(vars[k] ?? m))

/** 目錄的名稱；目錄沒有、或名稱就是代號時用字串檔（不露代號）。 */
function exerciseName(id: string, lang: Lang, catalog: Exercise[], t: T): string {
  const e = catalog.find((x) => x.id === id)
  if (e && e.name[lang] !== id) return e.name[lang]
  return (t as Record<string, string | undefined>)[`ex_${id}`] ?? id.replaceAll('_', ' ')
}

/**
 * AI 流程紀錄的入口頁（ROY-796）：左邊導覽列「AI 流程紀錄」不在即時頁時進這裡（即時頁這組拿過 200 時直接進那組）。
 * - 即時：最近一組拿過 200 的即時（`@/lib/live/liveLog`，記在這個瀏覽器）→ `/agent-log/web-<set_key>`。
 * - 最近的分析：訓練紀錄 API 的前 5 組（新到舊）；流程紀錄要用工作的 job_id，訓練紀錄只有 session_id，
 *   所以有報告的那組再讀一次報告拿 `trace.job_id`（和報告頁最上面的連結同一個來源）；沒有報告的不給連結。
 * - 其他 MCP 呼叫：不屬於任何一次分析的呼叫（`/agent-log/other`，例：存背景資料）。
 * 只讀前端本來就有的 API，不加後端。
 */
export default function AgentLogHomePage() {
  const t = useStrings(strings)
  const lang = useLang()
  const userId = useSetting('userId')
  const history = useGet<z.output<typeof History>>('/api/users/{user_id}/sessions', { user_id: userId })
  const catalog = useGet<z.output<typeof Catalog>>('/api/exercises').data?.exercises ?? []
  const live = useSyncExternalStore(subscribeLiveLog, getCurrentLiveLog) ?? lastLiveLog()
  const time = new Intl.DateTimeFormat(HTML_LANG[lang], { dateStyle: 'medium', timeStyle: 'short' })
  const sessions = history.data?.sessions.slice(0, RECENT) ?? []

  return (
    <section className="flex flex-col gap-(--gc-space-4)">
      <header>
        <h1 className="font-num text-[44px] leading-none font-bold tracking-wide uppercase">{t.title}</h1>
        <p className="mt-2 text-(--gc-muted)">{t.intro}</p>
      </header>

      <div>
        <h2 className={H2}>{t.liveTitle}</h2>
        {live ? (
          <Link to={toPath(PATHS.agentLog, { jobId: liveLogJobId(live) })} data-testid="agent-log-home-live" className={`${CARD} flex items-center gap-2 hover:border-(--gc-accent)`}>
            <span className="flex-1">
              <span className="block font-semibold">{fill(t.liveLast, { exercise: exerciseName(live.exercise, lang, catalog, t) })}</span>
              <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{time.format(live.at)}</span>
            </span>
            <ChevronRight aria-hidden className="size-5 text-(--gc-accent)" />
          </Link>
        ) : (
          <p data-testid="agent-log-home-live-empty" className={`${CARD} text-(--gc-muted)`}>
            {t.liveEmpty}
          </p>
        )}
      </div>

      <div>
        <h2 className={H2}>{t.analysesTitle}</h2>
        {history.loading ? (
          <p className="text-(--gc-muted)">{t.reportLoading}</p>
        ) : history.error ? (
          <p role="alert" className={`${CARD} flex items-center justify-between gap-2`}>
            <span>{t.loadError}</span>
            <button type="button" onClick={history.reload} className={LINK}>
              {t.retry}
            </button>
          </p>
        ) : sessions.length === 0 ? (
          <p data-testid="agent-log-home-analyses-empty" className={`${CARD} text-(--gc-muted)`}>
            {t.analysesEmpty}
          </p>
        ) : (
          <ul className="flex flex-col gap-(--gc-space-2)">
            {sessions.map((s) => (
              <AnalysisRow key={s.session_id} s={s} name={exerciseName(s.exercise, lang, catalog, t)} when={time.format(Date.parse(s.created_at))} t={t} />
            ))}
          </ul>
        )}
      </div>

      <div>
        <h2 className={H2}>{t.otherTitle}</h2>
        <Link to={toPath(PATHS.agentLog, { jobId: 'other' })} data-testid="agent-log-home-other" className={`${CARD} flex items-center gap-2 hover:border-(--gc-accent)`}>
          <span className="flex-1">
            <span className="block font-semibold">{t.otherTitle}</span>
            <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.otherBody}</span>
          </span>
          <ChevronRight aria-hidden className="size-5 text-(--gc-accent)" />
        </Link>
      </div>
    </section>
  )
}

/** 最近的一組分析：有報告才讀報告拿 job_id、給連結。 */
function AnalysisRow({ s, name, when, t }: { s: Session; name: string; when: string; t: T }) {
  return (
    <li data-testid="agent-log-home-analysis" data-session-id={s.session_id} className={`${CARD} flex flex-wrap items-baseline gap-x-3 gap-y-1`}>
      <span className="font-semibold">{name}</span>
      <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{fill(t.setLine, { n: s.set_index, reps: s.reps_counted })}</span>
      <time dateTime={s.created_at} className="text-(length:--gc-text-xs) text-(--gc-muted)">
        {when}
      </time>
      <span className="ml-auto text-(length:--gc-text-sm)">{s.report_available ? <JobLink sessionId={s.session_id} t={t} /> : <span className="text-(--gc-muted)">{t.noReport}</span>}</span>
    </li>
  )
}

function JobLink({ sessionId, t }: { sessionId: string; t: T }) {
  const report = useGet<z.output<typeof Report>>('/api/sessions/{session_id}/report', { session_id: sessionId })
  const jobId = report.data?.trace.job_id
  if (report.loading) return <span className="text-(--gc-muted)">{t.reportLoading}</span>
  if (!jobId) return <span className="text-(--gc-muted)">{t.reportError}</span>
  return (
    <Link to={toPath(PATHS.agentLog, { jobId })} className={LINK}>
      {t.open}
    </Link>
  )
}
