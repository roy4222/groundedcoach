import { ChevronRight, FileMinus } from 'lucide-react'
import { useState, useSyncExternalStore } from 'react'
import { Link } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { History } from '@contracts/history'
import { PATHS, toPath } from '@/app/paths'
import { useSetting } from '@/app/user'
import { Figure } from '@/components/figure/Figure'
import { NUM } from '@/components/hud/blocks'
import { ApiError, ContractError } from '@/lib/api/errors'
import { useGet } from '@/lib/api/useGet'
import { labelOf } from '@/lib/coach/zh'
import { HTML_LANG, useLang, useStrings, type Lang } from '@/lib/i18n'
import strings from './strings'

type Exercise = z.output<typeof Catalog>['exercises'][number]
type Session = z.output<typeof History>['sessions'][number]
type T = Record<keyof (typeof strings)['en'], string>

/** 寬螢幕跳出外殼 40rem 的內容寬度（最寬 72rem）。用 margin 不用 transform：小人放大是 position: fixed，被 transform 包住就放不大。 */
const WIDE =
  '[--gc-wide:min(calc(100vw-2rem),72rem)] lg:[--gc-wide:min(calc(100vw-var(--gc-rail-w)-2rem),72rem)] w-(--gc-wide) mx-[calc((100%-var(--gc-wide))/2)]'

function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (cb) => {
      const m = window.matchMedia(query)
      m.addEventListener('change', cb)
      return () => m.removeEventListener('change', cb)
    },
    () => window.matchMedia(query).matches,
  )
}

/** 一支影片＝一組；同一天的多組＝一次訓練（照 workout_date 分組）。日期新到舊，同一天裡照練的先後排。 */
function groupByDay(sessions: Session[]) {
  const days = new Map<string, Session[]>()
  for (const s of sessions) {
    const day = days.get(s.workout_date)
    if (day) day.push(s)
    else days.set(s.workout_date, [s])
  }
  return [...days]
    .sort(([a], [b]) => b.localeCompare(a))
    .map(([date, sets]) => ({ date, sets: sets.toSorted((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at)) }))
}

const fill = (template: string, vars: Record<string, number | string>) =>
  template.replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k] ?? `{${k}}`))

/** 「n 組」「n 下」：1 的時候用單數字串。 */
const count = (n: number, many: string, one: string) => (n === 1 ? one : fill(many, { n }))

/** 目錄的名稱；目錄沒有、或名稱就是代號時用字串檔的 `ex_<id>`（中文介面不露代號）。 */
function exerciseName(id: string, lang: Lang, catalog: Exercise[], t: T): string {
  const e = catalog.find((x) => x.id === id)
  if (e && e.name[lang] !== id) return e.name[lang]
  return (t as Record<string, string | undefined>)[`ex_${id}`] ?? id.replaceAll('_', ' ')
}

/** 錯誤短名：中文照 lib/coach/zh.ts 的對照表（沒有的用目錄的整句）；英文用代號換空格（目錄的英文是整句，太長）。 */
function ruleName(id: string, lang: Lang, catalog: Exercise[]): string {
  const code = id.replaceAll('_', ' ')
  if (lang === 'en') return code.charAt(0).toUpperCase() + code.slice(1)
  const full = catalog.flatMap((e) => e.common_errors).find((c) => c.rule_id === id)?.label.zh
  return labelOf('rule', id, lang, full ?? code)
}

/** 錯誤只顯示代碼，不顯示網址（live 模式的後端入口不上畫面）。 */
function describe(e: Error): string {
  if (e instanceof ContractError) return `${e.name}: ${e.schema}`
  if (e instanceof ApiError) return e.code
  return e.name
}

type RowProps = { s: Session; t: T; lang: Lang; catalog: Exercise[]; time: Intl.DateTimeFormat; onPoint: () => void }

function SetRow({ s, t, lang, catalog, time, onPoint }: RowProps) {
  const body = (
    <>
      <span data-testid="set-reps" className="w-12 shrink-0 text-center">
        <span className={`${NUM} block text-[30px]`}>{s.reps_counted}</span>{' '}
        <span className="text-[11px] text-(--gc-muted)">{t.repsUnit}</span>
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-(--gc-space-1)">
        <span className="font-semibold">
          <span data-testid="set-exercise" data-exercise={s.exercise}>
            {exerciseName(s.exercise, lang, catalog, t)}
          </span>
          <span className="font-normal text-(--gc-muted)">
            {' · '}
            <span data-testid="set-index">{fill(t.setIndex, { n: s.set_index })}</span>
          </span>
        </span>
        {s.top_errors.length > 0 ? (
          <ul className="flex flex-wrap gap-1">
            {s.top_errors.map((id, i) => (
              // 合約沒規定 top_errors 不重複，key 帶位置
              <li key={`${i}:${id}`} data-testid="set-error" data-rule={id} className="rounded bg-(--gc-status-fix-bg) px-1.5 py-0.5 text-(length:--gc-text-xs) text-(--gc-fix)">
                {ruleName(id, lang, catalog)}
              </li>
            ))}
          </ul>
        ) : (
          <span data-testid="set-no-errors" className="w-fit rounded bg-(--gc-status-ok-bg) px-1.5 py-0.5 text-(length:--gc-text-xs) text-(--gc-ok)">
            {t.noErrors}
          </span>
        )}
      </div>
      <span className="flex shrink-0 flex-col items-end gap-(--gc-space-1) text-(length:--gc-text-sm) text-(--gc-muted)">
        <time data-testid="set-time" dateTime={s.created_at} className="font-num text-(length:--gc-text-base) tabular-nums">
          {time.format(new Date(s.created_at))}
        </time>
        {!s.report_available && (
          // 合約的 report_available: false 是「還在跑或失敗」，分不出哪一種，所以只說沒有報告
          <span data-testid="set-no-report" className="inline-flex items-center gap-1 text-(length:--gc-text-xs)">
            <FileMinus aria-hidden className="size-3.5" />
            {t.noReport}
          </span>
        )}
      </span>
      {s.report_available && <ChevronRight aria-hidden className="size-5 shrink-0 self-center text-(--gc-muted)" />}
    </>
  )
  const box = 'flex min-h-(--gc-tap) items-center gap-(--gc-space-3) rounded-(--gc-radius) border border-current/10 bg-(--gc-panel) p-(--gc-space-3)'
  return (
    <li data-testid="history-set" data-session-id={s.session_id} onPointerEnter={onPoint} onFocus={onPoint}>
      {s.report_available ? (
        <Link
          to={toPath(PATHS.report, { sessionId: s.session_id })}
          title={t.viewReport}
          className={`${box} hover:border-(--gc-accent) focus-visible:outline-2 focus-visible:outline-(--gc-accent)`}
        >
          {body}
        </Link>
      ) : (
        // 沒有報告的那組不能點（手機上點一下照樣有 pointerenter，小人會換）
        <div className={box}>{body}</div>
      )}
    </li>
  )
}

/**
 * 訓練紀錄：照日期分組的每一組（動作、次數、主要錯誤、時間），點了開那組的報告。
 * 旁邊一個小人（整頁只放 1 個，Spec）示範指到的那一組的動作：滑鼠移上去、鍵盤 focus、手機點一下都算。
 */
export default function HistoryPage() {
  const t = useStrings(strings)
  const lang = useLang()
  const userId = useSetting('userId')
  const wide = useMedia('(min-width: 1024px)')
  const history = useGet<z.output<typeof History>>('/api/users/{user_id}/sessions', { user_id: userId })
  const catalog = useGet<z.output<typeof Catalog>>('/api/exercises').data?.exercises ?? []
  const [pointed, setPointed] = useState<string | null>(null)
  const sessions = history.data?.sessions ?? []

  const dateFormat = new Intl.DateTimeFormat(HTML_LANG[lang], { weekday: 'short', year: 'numeric', month: 'numeric', day: 'numeric' })
  const formatDate = (iso: string) => {
    const [y, m, d] = iso.split('-').map(Number) as [number, number, number]
    return dateFormat.format(new Date(y, m - 1, d)) // 當地日期，不經 UTC 換算
  }
  const time = new Intl.DateTimeFormat(HTML_LANG[lang], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
  const shown = pointed ?? sessions[0]?.exercise
  const motion = catalog.find((e) => e.id === shown)?.motion_id ?? shown
  const reps = sessions.reduce((n, s) => n + s.reps_counted, 0)

  return (
    <section className={`flex flex-col gap-(--gc-space-6) ${WIDE}`}>
      <header className="flex flex-col gap-(--gc-space-2)">
        <h1 className={`${NUM} text-[36px] tracking-wide uppercase lg:text-[44px]`}>{t.title}</h1>
        {sessions.length > 0 && (
          <p data-testid="history-summary" className="text-[15px] text-(--gc-muted)">
            {fill(t.sub, { sets: count(sessions.length, t.sets, t.setsOne), reps: count(reps, t.reps, t.repsOne) })}
          </p>
        )}
      </header>

      {history.loading && (
        <p role="status" className="text-(--gc-muted)">
          {t.loading}
        </p>
      )}

      {history.error && (
        <div role="alert" className="flex flex-col items-start gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-4)">
          <p className="font-semibold">{t.loadFailed}</p>
          <code className="text-(length:--gc-text-xs) text-(--gc-muted)">{describe(history.error)}</code>
          <button
            type="button"
            onClick={history.reload}
            className="min-h-(--gc-tap) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-4) font-medium"
          >
            {t.retry}
          </button>
        </div>
      )}

      {history.data && sessions.length === 0 && (
        <div
          data-testid="history-empty"
          className="flex flex-col items-center gap-(--gc-space-3) rounded-(--gc-radius) border border-dashed border-(--gc-border) bg-(--gc-surface) p-(--gc-space-6) text-center"
        >
          <h2 className="text-(length:--gc-text-lg) font-semibold">{t.emptyTitle}</h2>
          <p className="text-(--gc-muted)">{t.emptyBody}</p>
          <Link
            to={PATHS.home}
            className="inline-flex min-h-(--gc-tap) items-center rounded-full bg-(--gc-accent) px-(--gc-space-6) font-semibold text-(--gc-accent-fg)"
          >
            {t.goTrain}
          </Link>
        </div>
      )}

      {shown && motion && (
        <div className="grid items-start gap-(--gc-space-6) lg:grid-cols-[minmax(0,1fr)_17rem]">
          <aside
            data-testid="history-figure"
            data-exercise={shown}
            className="flex items-center gap-(--gc-space-4) rounded-(--gc-radius) border border-current/10 bg-(--gc-panel) p-(--gc-space-3) lg:sticky lg:top-20 lg:order-last lg:flex-col lg:p-(--gc-space-4)"
          >
            <Figure exerciseId={motion} size={wide ? 232 : 88} />
            <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{fill(t.figure, { name: exerciseName(shown, lang, catalog, t) })}</span>
          </aside>
          <div className="flex min-w-0 flex-col gap-(--gc-space-6)">
            {groupByDay(sessions).map(({ date, sets }) => (
              <section key={date} data-testid="history-day" aria-labelledby={`day-${date}`} className="flex flex-col gap-(--gc-space-2)">
                <h2 id={`day-${date}`} className="flex items-baseline justify-between gap-(--gc-space-2) border-b border-current/10 pb-1">
                  <time dateTime={date} className={`${NUM} text-[26px]`}>
                    {formatDate(date)}
                  </time>
                  <span className="text-(length:--gc-text-sm) font-normal text-(--gc-muted)">
                    {count(sets.length, t.sets, t.setsOne)} · {count(sets.reduce((n, s) => n + s.reps_counted, 0), t.reps, t.repsOne)}
                  </span>
                </h2>
                <ul className="flex flex-col gap-(--gc-space-2)">
                  {sets.map((s) => (
                    <SetRow key={s.session_id} s={s} t={t} lang={lang} catalog={catalog} time={time} onPoint={() => setPointed(s.exercise)} />
                  ))}
                </ul>
              </section>
            ))}
          </div>
        </div>
      )}
    </section>
  )
}
