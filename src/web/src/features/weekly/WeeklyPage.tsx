import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { PATHS } from '@/app/paths'
import { useSetting } from '@/app/user'
import { api } from '@/lib/api/client'
import { useStrings } from '@/lib/i18n'
import { TempoLine, VolumeBars } from './charts'
import { fmt, hasTraining, rankErrors, ruleLabel, weekLabel, type Weekly } from './stats'
import strings from './strings'

/**
 * 每週分析頁：只打 C1c 的 GET /api/users/{user_id}/weekly（回應照合約驗過才進畫面）。
 * 只顯示量得準的單位：次數、組數、下數、秒、度。
 */
type State = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; data: Weekly }

const CARD = 'flex flex-col gap-(--gc-space-3) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)'
const H2 = 'text-(length:--gc-text-lg) font-semibold'
const BUTTON =
  'inline-flex min-h-(--gc-tap) items-center justify-center self-start rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-4) text-(length:--gc-text-sm) font-semibold'

function useWeekly(userId: string, attempt: number): State {
  // 換模式、後端網址、通行碼、使用者都重抓（key 只放在記憶體裡）
  const mode = useSetting('mode')
  const apiBase = useSetting('apiBase')
  const accessCode = useSetting('accessCode')
  const [state, setState] = useState<State & { key: string }>({ status: 'loading', key: '' })
  const key = JSON.stringify([mode, apiBase, accessCode, userId, attempt])
  useEffect(() => {
    const ctl = new AbortController()
    api
      .get<Weekly>('/api/users/{user_id}/weekly', { params: { user_id: userId }, signal: ctl.signal })
      .then((data) => setState({ status: 'ready', data, key }))
      .catch((error: Error) => {
        if (!ctl.signal.aborted) setState({ status: 'error', message: error.message, key })
      })
    return () => ctl.abort()
  }, [key, userId])
  // 換了使用者／模式、新的結果還沒回來前顯示載入中，不顯示上一份資料
  return state.key === key ? state : { status: 'loading' }
}

export default function WeeklyPage() {
  const t = useStrings(strings)
  const userId = useSetting('userId')
  const [attempt, setAttempt] = useState(0)
  const state = useWeekly(userId, attempt)

  return (
    <section className="flex flex-col gap-(--gc-space-6)" data-testid="weekly-page" data-state={state.status}>
      <header className="flex flex-col gap-(--gc-space-2)">
        <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
        <p className="text-(--gc-muted)">{t.intro}</p>
      </header>

      {state.status === 'loading' && <p className="text-(--gc-muted)">{t.loading}</p>}

      {state.status === 'error' && (
        <div role="alert" data-testid="weekly-error" className={`${CARD} border-(--gc-status-fix) bg-(--gc-status-fix-bg)`}>
          <p className="font-semibold">{t.loadFailed}</p>
          <p className="break-all text-(length:--gc-text-sm) text-(--gc-muted)">{state.message}</p>
          <button type="button" className={BUTTON} onClick={() => setAttempt((n) => n + 1)}>
            {t.retry}
          </button>
        </div>
      )}

      {state.status === 'ready' && !hasTraining(state.data.weeks) && (
        <div data-testid="weekly-empty" className={CARD}>
          <h2 className={H2}>{t.emptyTitle}</h2>
          <p className="text-(--gc-muted)">{t.emptyBody}</p>
          <Link to={PATHS.home} className={BUTTON}>
            {t.emptyAction}
          </Link>
        </div>
      )}

      {state.status === 'ready' && hasTraining(state.data.weeks) && <WeeklyBody data={state.data} />}
    </section>
  )
}

function WeeklyBody({ data }: { data: Weekly }) {
  const t = useStrings(strings)
  const { weeks } = data
  const errors = rankErrors(weeks)
  const hasTempo = weeks.some((w) => w.metrics.tempo_eccentric_sec !== null)
  const tempoPoints = weeks.filter((w) => w.metrics.tempo_eccentric_sec !== null).length
  const cell = (v: number | null) => fmt(v) ?? t.noValue

  return (
    <>
      <section className={CARD} aria-labelledby="weekly-volume">
        <h2 id="weekly-volume" className={H2}>
          {t.volumeTitle}
        </h2>
        <VolumeBars weeks={weeks} labels={{ title: t.volumeChart, workouts: t.workouts, sets: t.sets }} />
      </section>

      <section className={CARD} aria-labelledby="weekly-errors">
        <h2 id="weekly-errors" className={H2}>
          {t.errorsTitle}
        </h2>
        {errors.length === 0 ? (
          <p className="text-(--gc-muted)">{t.errorsNone}</p>
        ) : (
          <>
            <ol className="flex flex-col gap-(--gc-space-2)" data-testid="error-ranking">
              {errors.map((e, i) => (
                <li
                  key={e.rule_id}
                  data-testid="error-rank"
                  data-rule={e.rule_id}
                  data-count={e.count}
                  className="flex items-center gap-(--gc-space-3)"
                >
                  <span className="w-6 text-right font-bold tabular-nums">{i + 1}.</span>
                  <span className="flex-1">{ruleLabel(e.rule_id)}</span>
                  <span className="font-semibold tabular-nums">{t.times.replace('{n}', String(e.count))}</span>
                </li>
              ))}
            </ol>
            <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.errorsNote}</p>
          </>
        )}
      </section>

      <section className={CARD} aria-labelledby="weekly-tempo">
        <h2 id="weekly-tempo" className={H2}>
          {t.tempoTitle}
        </h2>
        {hasTempo ? (
          <TempoLine weeks={weeks} labels={{ title: t.tempoChart, sec: t.sec, noValue: t.noValue }} />
        ) : (
          <p className="text-(--gc-muted)">{t.tempoNone}</p>
        )}
        {hasTempo && tempoPoints < 2 && (
          <p data-testid="tempo-no-trend" className="text-(length:--gc-text-sm) text-(--gc-muted)">
            {t.tempoNoTrend}
          </p>
        )}
      </section>

      <section className={CARD} aria-labelledby="weekly-table">
        <h2 id="weekly-table" className={H2}>
          {t.tableTitle}
        </h2>
        <div className="overflow-x-auto">
          <table data-testid="weekly-table" className="w-full text-(length:--gc-text-sm) tabular-nums">
            <thead>
              <tr className="text-left text-(--gc-muted)">
                <th className="py-(--gc-space-1) pr-(--gc-space-2) font-medium">{t.colWeek}</th>
                <th className="pr-(--gc-space-2) text-right font-medium">{t.workouts}</th>
                <th className="pr-(--gc-space-2) text-right font-medium">{t.sets}</th>
                <th className="pr-(--gc-space-2) text-right font-medium">{t.colReps}</th>
                <th className="pr-(--gc-space-2) text-right font-medium">{t.colTempo}</th>
                <th className="text-right font-medium">{t.colLr}</th>
              </tr>
            </thead>
            <tbody>
              {weeks.map((w) => (
                <tr key={w.week_start} data-week={w.week_start} className="border-t border-(--gc-border)">
                  <td className="py-(--gc-space-1) pr-(--gc-space-2)">{weekLabel(w.week_start)}</td>
                  <td className="pr-(--gc-space-2) text-right">{w.sessions}</td>
                  <td className="pr-(--gc-space-2) text-right">{w.sets}</td>
                  <td className="pr-(--gc-space-2) text-right">{w.reps}</td>
                  <td className="pr-(--gc-space-2) text-right">{cell(w.metrics.tempo_eccentric_sec)}</td>
                  <td className="text-right">{cell(w.metrics.lr_diff_deg)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
