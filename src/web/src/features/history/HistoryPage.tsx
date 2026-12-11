import { ChevronRight, FileMinus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import type { z } from 'zod'
import type { History } from '@contracts/history'
import { PATHS, toPath } from '@/app/paths'
import { Status } from '@/app/Status'
import { useSetting } from '@/app/user'
import { ApiError, ContractError } from '@/lib/api/errors'
import { api } from '@/lib/api/client'
import { HTML_LANG, useLang, useStrings } from '@/lib/i18n'
import strings from './strings'

/** 只打 C1c 這一個端點；真後端在 D8c2 驗。 */
const ENDPOINT = '/api/users/{user_id}/sessions'

type Session = z.output<typeof History>['sessions'][number]
type T = Record<keyof (typeof strings)['en'], string>
type State = { kind: 'loading' } | { kind: 'error'; detail: string } | { kind: 'ok'; sessions: Session[] }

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

const fill = (template: string, vars: Record<string, number>) =>
  template.replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k] ?? `{${k}}`))

/** 「n 組」「n 下」：1 的時候用單數字串。 */
const count = (n: number, many: string, one: string) => (n === 1 ? one : fill(many, { n }))

/** `ex_<id>`／`err_<id>` 的短名稱；沒列到的顯示 id 本身（底線換空格）。 */
const nameOf = (t: T, prefix: 'ex_' | 'err_', id: string) =>
  (t as Record<string, string | undefined>)[prefix + id] ?? id.replaceAll('_', ' ')

/** 錯誤只顯示代碼，不顯示網址（live 模式的後端入口不上畫面）。 */
function describe(e: unknown): string {
  if (e instanceof ContractError) return `${e.name}: ${e.schema}`
  if (e instanceof ApiError) return e.code
  return e instanceof Error ? e.name : 'unknown'
}

function SetRow({ s, t }: { s: Session; t: T }) {
  const body = (
    <>
      <div className="flex flex-1 flex-col gap-(--gc-space-1)">
        <span data-testid="set-exercise" data-exercise={s.exercise} className="font-semibold">
          {nameOf(t, 'ex_', s.exercise)}
        </span>
        <span className="text-(length:--gc-text-sm) text-(--gc-muted)">
          <span data-testid="set-index">{fill(t.setIndex, { n: s.set_index })}</span>
          {' · '}
          <span data-testid="set-reps">{count(s.reps_counted, t.reps, t.repsOne)}</span>
        </span>
        {s.top_errors.length > 0 ? (
          <ul className="flex flex-wrap gap-(--gc-space-1)">
            {s.top_errors.map((id, i) => (
              // 合約沒規定 top_errors 不重複，key 帶位置
              <li key={`${i}:${id}`} data-testid="set-error" data-rule={id}>
                <Status kind="fix" label={nameOf(t, 'err_', id)} />
              </li>
            ))}
          </ul>
        ) : (
          <span data-testid="set-no-errors">
            <Status kind="ok" label={t.noErrors} />
          </span>
        )}
      </div>
      {s.report_available ? (
        <ChevronRight aria-hidden className="size-5 shrink-0 self-center text-(--gc-muted)" />
      ) : (
        // 合約的 report_available: false 是「還在跑或失敗」，分不出哪一種，所以只說沒有報告
        <span data-testid="set-no-report" className="flex shrink-0 items-center gap-(--gc-space-1) self-center text-(length:--gc-text-xs) text-(--gc-muted)">
          <FileMinus aria-hidden className="size-4" />
          {t.noReport}
        </span>
      )}
    </>
  )
  const box = 'flex min-h-(--gc-tap) gap-(--gc-space-3) p-(--gc-space-3)'
  return (
    <li data-testid="history-set" data-session-id={s.session_id} className="border-t border-(--gc-border) first:border-t-0">
      {s.report_available ? (
        <Link
          to={toPath(PATHS.report, { sessionId: s.session_id })}
          title={t.viewReport}
          className={`${box} hover:bg-(--gc-bg) focus-visible:outline-2 focus-visible:outline-(--gc-accent)`}
        >
          {body}
        </Link>
      ) : (
        <div className={box}>{body}</div>
      )}
    </li>
  )
}

export default function HistoryPage() {
  const t = useStrings(strings)
  const lang = useLang()
  const userId = useSetting('userId')
  const mode = useSetting('mode')
  const [attempt, setAttempt] = useState(0)
  // 換人、換資料來源、按重試都重抓；結果記著是哪一次抓的，對不上就當作還在載入。
  const key = `${mode}|${userId}|${attempt}`
  const [result, setResult] = useState<{ key: string; state: State }>()
  const state: State = result?.key === key ? result.state : { kind: 'loading' }

  useEffect(() => {
    const ctl = new AbortController()
    api
      .get<z.output<typeof History>>(ENDPOINT, { params: { user_id: userId }, signal: ctl.signal })
      .then((h) => setResult({ key, state: { kind: 'ok', sessions: h.sessions } }))
      .catch((e: unknown) => {
        if (ctl.signal.aborted) return
        console.error(e)
        setResult({ key, state: { kind: 'error', detail: describe(e) } })
      })
    return () => ctl.abort()
  }, [key, userId])

  const dateFormat = new Intl.DateTimeFormat(HTML_LANG[lang], { weekday: 'short', year: 'numeric', month: 'short', day: 'numeric' })
  const formatDate = (iso: string) => {
    const [y, m, d] = iso.split('-').map(Number) as [number, number, number]
    return dateFormat.format(new Date(y, m - 1, d)) // 當地日期，不經 UTC 換算
  }

  return (
    <section className="flex flex-col gap-(--gc-space-4)">
      <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
      <p className="text-(--gc-muted)">{t.intro}</p>

      {state.kind === 'loading' && (
        <p role="status" className="text-(--gc-muted)">
          {t.loading}
        </p>
      )}

      {state.kind === 'error' && (
        <div role="alert" className="flex flex-col items-start gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-4)">
          <p className="font-semibold">{t.loadFailed}</p>
          <code className="text-(length:--gc-text-xs) text-(--gc-muted)">{state.detail}</code>
          <button
            type="button"
            onClick={() => setAttempt((n) => n + 1)}
            className="min-h-(--gc-tap) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-4) font-medium"
          >
            {t.retry}
          </button>
        </div>
      )}

      {state.kind === 'ok' && state.sessions.length === 0 && (
        <div
          data-testid="history-empty"
          className="flex flex-col items-center gap-(--gc-space-3) rounded-(--gc-radius) border border-dashed border-(--gc-border) bg-(--gc-surface) p-(--gc-space-6) text-center"
        >
          <h2 className="text-(length:--gc-text-lg) font-semibold">{t.emptyTitle}</h2>
          <p className="text-(--gc-muted)">{t.emptyBody}</p>
          <Link
            to={PATHS.home}
            className="inline-flex min-h-(--gc-tap) items-center rounded-(--gc-radius) bg-(--gc-accent) px-(--gc-space-6) font-semibold text-(--gc-accent-fg)"
          >
            {t.goTrain}
          </Link>
        </div>
      )}

      {state.kind === 'ok' &&
        groupByDay(state.sessions).map(({ date, sets }) => {
          const reps = sets.reduce((n, s) => n + s.reps_counted, 0)
          return (
            <section key={date} data-testid="history-day" aria-labelledby={`day-${date}`} className="flex flex-col gap-(--gc-space-2)">
              <h2 id={`day-${date}`} className="flex items-baseline justify-between gap-(--gc-space-2)">
                <time dateTime={date} className="text-(length:--gc-text-lg) font-semibold">
                  {formatDate(date)}
                </time>
                <span className="text-(length:--gc-text-sm) font-normal text-(--gc-muted)">
                  {count(sets.length, t.sets, t.setsOne)} · {count(reps, t.reps, t.repsOne)}
                </span>
              </h2>
              <ul className="overflow-hidden rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface)">
                {sets.map((s) => (
                  <SetRow key={s.session_id} s={s} t={t} />
                ))}
              </ul>
            </section>
          )
        })}
    </section>
  )
}
