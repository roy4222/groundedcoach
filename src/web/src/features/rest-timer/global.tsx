import { X } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { matchPath, useLocation } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { UserProfile } from '@contracts/user_profile'
import { PATHS } from '@/app/paths'
import { api } from '@/lib/api/client'
import { useLang, useStrings } from '@/lib/i18n'
import { getSetting } from '@/lib/settings'
import { useWakeLock } from '@/lib/useWakeLock'
import { adviceStrings, clearPlan, planSeconds, planStore, rememberJobSessions, retargetOnJobDone, sessionForJob } from './advice'
import strings from './strings'
import { createRestTimer, FALLBACK_REST_SEC, restSecondsFor, startOnSetEnd, STEP_SEC } from './timer'

/**
 * 組間休息倒數：全域浮層，每一頁都在。收到 `set_end`（頁面內錄影按停或到上限）就自動開始，不用按、不用打字。
 * 秒數讀動作目錄的 rest_sec_by_level，程度讀使用者背景；讀不到用 FALLBACK_REST_SEC。
 * 選片上傳沒有「一組結束」的時間點：上傳、分析中、報告頁另有「開始休息」按鈕。
 */

const LOOKUP_TIMEOUT_MS = 5000
const MANUAL_START_PATHS = [PATHS.upload, PATHS.job, PATHS.report]

async function loadRestSeconds(exercise: string | null): Promise<number> {
  const [catalog, profile] = await Promise.allSettled([
    api.get<z.output<typeof Catalog>>('/api/exercises', { timeoutMs: LOOKUP_TIMEOUT_MS }),
    api.get<z.output<typeof UserProfile>>('/api/users/{user_id}/profile', {
      params: { user_id: getSetting('userId') },
      timeoutMs: LOOKUP_TIMEOUT_MS,
    }),
  ])
  // 背景讀不到當新手（和後端「還沒填背景」的預設一樣）
  const level = profile.status === 'fulfilled' ? profile.value.level : 'beginner'
  const sec = catalog.status === 'fulfilled' && exercise ? restSecondsFor(catalog.value, exercise, level) : null
  return sec ?? FALLBACK_REST_SEC
}

/** 倒數開始前先問休息建議（有 session 才問）；問不到用目錄的預設秒數。面板顯示理由或「預設值」。 */
const secondsFor = (sessionId: string | null, exercise: string | null) =>
  planSeconds(sessionId, () => loadRestSeconds(exercise), FALLBACK_REST_SEC)

/** 報告頁用網址上的 session；分析中頁用該工作結束時記下的 session；其他（剛錄完）沒有。 */
function sessionIdAt(pathname: string): string | null {
  const report = matchPath(PATHS.report, pathname)?.params.sessionId
  if (report) return report
  const jobId = matchPath(PATHS.job, pathname)?.params.jobId
  return jobId ? sessionForJob(jobId) : null
}

// 提示音：iOS 要使用者點過畫面才出聲，所以每次點畫面時確認聲音是開的（切到背景回來可能又被暫停）；iOS 不支援震動。
const UNLOCK_EVENTS = ['click', 'touchend'] as const
let audio: AudioContext | null = null
function unlockAudio() {
  try {
    if (!audio && typeof AudioContext !== 'undefined') audio = new AudioContext()
    if (audio && audio.state !== 'running') void audio.resume().catch(() => {})
  } catch {
    audio = null
  }
}
function chime() {
  try {
    if (navigator.userActivation?.hasBeenActive) navigator.vibrate?.([200, 100, 200])
    if (!audio || audio.state !== 'running') return
    for (let i = 0; i < 3; i++) {
      const at = audio.currentTime + i * 0.3
      const osc = audio.createOscillator()
      const gain = audio.createGain()
      osc.frequency.value = 880
      gain.gain.setValueAtTime(0.2, at)
      gain.gain.exponentialRampToValueAtTime(0.001, at + 0.2)
      osc.connect(gain).connect(audio.destination)
      osc.start(at)
      osc.stop(at + 0.2)
    }
  } catch {
    // 出不了聲也不影響倒數；畫面上的提示照樣出現
  }
}

const timer = createRestTimer({ onDone: chime })

/** 最近的動作（分析中、報告頁網址上沒有動作時，「開始休息」用它）；記在分頁裡，重新整理後還在。 */
const LAST_EXERCISE_KEY = 'gc.rest.lastExercise'
let lastExercise: string | null = null
function rememberExercise(id: string) {
  lastExercise = id
  try {
    sessionStorage.setItem(LAST_EXERCISE_KEY, id)
  } catch {
    // 瀏覽器不給存：只記在記憶體
  }
}
function recallExercise(): string | null {
  if (lastExercise) return lastExercise
  try {
    return sessionStorage.getItem(LAST_EXERCISE_KEY)
  } catch {
    return null
  }
}

function mmss(sec: number): string {
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`
}

const BUTTON =
  'inline-flex min-h-(--gc-tap) min-w-(--gc-tap) items-center justify-center rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-3) text-(length:--gc-text-sm) font-semibold'
const PANEL =
  'fixed inset-x-(--gc-space-4) bottom-[calc(var(--gc-nav-height)+var(--gc-space-2))] z-20 mx-auto max-w-(--gc-content-max) rounded-(--gc-radius) border p-(--gc-space-3) shadow-lg md:bottom-(--gc-space-4)'

export default function RestTimer() {
  const t = useStrings(strings)
  const state = useSyncExternalStore(timer.subscribe, timer.get)
  const [, setTick] = useState(0)
  const location = useLocation()
  const queryExercise = new URLSearchParams(location.search).get('exercise')
  const running = state.phase === 'running'
  const lang = useLang()
  const a = useStrings(adviceStrings)
  const plan = useSyncExternalStore(planStore.subscribe, planStore.get)
  useWakeLock(running)

  useEffect(() => {
    if (queryExercise) rememberExercise(queryExercise)
  }, [queryExercise])
  useEffect(() => rememberJobSessions(), [])
  useEffect(
    () =>
      startOnSetEnd(timer, (exercise) => {
        rememberExercise(exercise)
        return secondsFor(null, exercise)
      }),
    [],
  )
  // 錄完先用預設秒數；這組分析完（job_done）就改成建議秒數，起點仍是錄完那刻
  useEffect(() => retargetOnJobDone(timer), [])
  // 手機的觸控要到 click／touchend 才算使用者手勢（pointerdown 不算），聲音在這時解鎖
  useEffect(() => {
    for (const type of UNLOCK_EVENTS) document.addEventListener(type, unlockAudio)
    return () => {
      for (const type of UNLOCK_EVENTS) document.removeEventListener(type, unlockAudio)
    }
  }, [])
  // 倒數中：每 250 毫秒重畫；回前景時馬上照時間差重算
  useEffect(() => {
    if (!running) return
    const refresh = () => {
      timer.sync()
      setTick((n) => n + 1)
    }
    const id = setInterval(refresh, 250)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      clearInterval(id)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [running])

  const fill = (s: string) => s.replace('{sec}', String(STEP_SEC))
  const plus = (
    <button type="button" className={BUTTON} aria-label={fill(t.plusLabel)} onClick={() => timer.adjust(STEP_SEC)}>
      {fill(t.plus)}
    </button>
  )
  const close = (
    <button type="button" className={BUTTON} aria-label={t.close} onClick={() => {
        timer.dismiss()
        clearPlan()
      }}>
      <X aria-hidden className="size-5" />
    </button>
  )

  if (state.phase === 'idle') {
    if (!MANUAL_START_PATHS.some((p) => matchPath(p, location.pathname))) return null
    const startManually = () => {
      const go = timer.startLater()
      void secondsFor(sessionIdAt(location.pathname), queryExercise ?? recallExercise()).then(go)
    }
    return (
      <button
        type="button"
        data-testid="rest-start"
        onClick={startManually}
        className={`${BUTTON} fixed bottom-[calc(var(--gc-nav-height)+var(--gc-space-2))] right-(--gc-space-4) z-20 shadow-lg md:bottom-(--gc-space-4)`}
      >
        {t.startRest}
      </button>
    )
  }

  if (state.phase === 'done')
    return (
      <section
        aria-label={t.region}
        data-testid="rest-timer"
        data-phase="done"
        className={`${PANEL} border-(--gc-status-ok) bg-(--gc-status-ok-bg)`}
      >
        <div className="flex items-center gap-(--gc-space-2)">
          <p role="alert" className="flex-1 text-(length:--gc-text-lg) font-bold text-(--gc-status-ok)">
            {t.done}
          </p>
          {plus}
          {close}
        </div>
      </section>
    )

  const sec = timer.remaining()
  return (
    <section aria-label={t.region} data-testid="rest-timer" data-phase="running" className={`${PANEL} border-(--gc-border) bg-(--gc-surface)`}>
      <div className="flex items-center gap-(--gc-space-2)">
        <div className="flex flex-1 flex-col">
          <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.resting}</span>
          <span
            role="timer"
            aria-label={t.remaining}
            data-testid="rest-remaining"
            data-sec={sec}
            className="font-mono text-[calc(var(--gc-text-2xl)*1.5)] font-bold leading-none tabular-nums"
          >
            {mmss(sec)}
          </span>
        </div>
        <button type="button" className={BUTTON} aria-label={fill(t.minusLabel)} onClick={() => timer.adjust(-STEP_SEC)}>
          {fill(t.minus)}
        </button>
        {plus}
        {close}
      </div>
      {plan && (
        <p
          data-testid="rest-reason"
          data-source={plan.source}
          data-sec={plan.seconds}
          className="mt-(--gc-space-2) text-(length:--gc-text-sm) text-(--gc-muted)"
        >
          {plan.source === 'advice' ? (
            plan.reason[lang]
          ) : (
            <>
              <span className="mr-(--gc-space-2) rounded-full bg-(--gc-status-unknown-bg) px-(--gc-space-2) font-semibold text-(--gc-status-unknown)">
                {a.defaultValue}
              </span>
              {a.defaultHint}
            </>
          )}
        </p>
      )}
    </section>
  )
}
