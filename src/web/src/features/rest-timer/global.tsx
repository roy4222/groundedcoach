import { X } from 'lucide-react'
import { useEffect, useLayoutEffect, useState, useSyncExternalStore, type CSSProperties } from 'react'
import { matchPath, useLocation } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import type { UserProfile } from '@contracts/user_profile'
import { PATHS } from '@/app/paths'
import { api } from '@/lib/api/client'
import { useStrings } from '@/lib/i18n'
import { getSetting } from '@/lib/settings'
import { useWakeLock } from '@/lib/useWakeLock'
import strings from './strings'
import { createRestTimer, FALLBACK_REST_SEC, listenLivePause, restSecondsFor, startOnSetEnd, STEP_SEC } from './timer'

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
  'fixed inset-x-(--gc-space-4) bottom-[calc(var(--gc-nav-height)+var(--gc-space-2))] z-20 mx-auto max-w-(--gc-content-max) rounded-(--gc-radius) border p-(--gc-space-3) shadow-lg lg:bottom-(--gc-space-4) lg:left-[calc(var(--gc-rail-w)+var(--gc-space-4))]'

/** 倒數面板出現時，`<html>` 上的這個變數＝面板頂端離畫面底的距離（面板高＋它的 bottom）；沒有面板時不設。 */
const REST_SPACE_VAR = '--gc-rest-space'

/**
 * 倒數面板浮在導覽列上方：頁面最後放一塊和面板一樣高（再加上面板離導覽列的距離）的空白，
 * 捲到底時最後的內容（例：上傳鈕）在面板上方，不會被蓋住。
 * 自己捲動的固定版面（即時頁）不在頁面流裡，空白推不動它：改讀 `--gc-rest-space` 把底往上收，讓出面板的位置。
 */
function PanelSpace({ panel }: { panel: HTMLElement | null }) {
  const [h, setH] = useState(0)
  useLayoutEffect(() => {
    // 倒數關掉再開時，state 裡可能還是上一個（已移除的）面板：等 ref 換成新的再量
    if (!panel?.isConnected) return
    const root = document.documentElement
    const measure = () => {
      setH(panel.offsetHeight)
      root.style.setProperty(REST_SPACE_VAR, `${panel.offsetHeight + (parseFloat(getComputedStyle(panel).bottom) || 0)}px`)
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(panel)
    // 跨過 1024 寬時面板的 bottom 會變（導覽列在底部／左側）
    window.addEventListener('resize', measure)
    return () => {
      ro.disconnect()
      window.removeEventListener('resize', measure)
      root.style.removeProperty(REST_SPACE_VAR)
    }
  }, [panel])
  return (
    <div
      aria-hidden
      data-testid="rest-panel-spacer"
      style={{ '--rest-panel-h': `${h}px` } as CSSProperties}
      className="h-[calc(var(--rest-panel-h)+var(--gc-space-2))] lg:h-[calc(var(--rest-panel-h)+var(--gc-space-4))]"
    />
  )
}

export default function RestTimer() {
  const t = useStrings(strings)
  const state = useSyncExternalStore(timer.subscribe, timer.get)
  const [, setTick] = useState(0)
  const [panel, setPanel] = useState<HTMLElement | null>(null)
  const location = useLocation()
  // 動作在查詢字串（`/capture?exercise=`）或上傳頁的路徑（`/upload/<動作>`）
  const queryExercise =
    new URLSearchParams(location.search).get('exercise') ?? matchPath(PATHS.upload, location.pathname)?.params.exerciseId ?? null
  const running = state.phase === 'running'
  useWakeLock(running)

  useEffect(() => {
    if (queryExercise) rememberExercise(queryExercise)
  }, [queryExercise])
  useEffect(
    () =>
      startOnSetEnd(timer, (exercise) => {
        rememberExercise(exercise)
        return loadRestSeconds(exercise)
      }),
    [],
  )
  // 即時頁按暫停：倒數跟著停，按繼續接著倒（ROY-796）
  useEffect(() => listenLivePause(timer), [])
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
    <button type="button" className={BUTTON} aria-label={t.close} onClick={() => timer.dismiss()}>
      <X aria-hidden className="size-5" />
    </button>
  )

  if (state.phase === 'idle') {
    if (!MANUAL_START_PATHS.some((p) => matchPath(p, location.pathname))) return null
    const startManually = () => {
      const go = timer.startLater()
      void loadRestSeconds(queryExercise ?? recallExercise()).then(go)
    }
    // 放在導覽列上方自己的一整條，不浮在內容上；頁面底部留出同樣的高度，捲到底時最後的內容（例：上傳鈕）不會被蓋住
    return (
      <>
        <div aria-hidden data-testid="rest-dock-spacer" className="h-(--gc-rest-dock)" />
        <div
          data-testid="rest-dock"
          className="fixed inset-x-0 bottom-(--gc-nav-height) z-20 h-(--gc-rest-dock) border-t border-(--gc-border) bg-(--gc-surface) lg:bottom-0 lg:left-(--gc-rail-w)"
        >
          <div className="mx-auto flex h-full max-w-(--gc-content-max) items-center justify-end gap-(--gc-space-3) px-(--gc-space-4)">
            <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.startRestHint}</span>
            <button type="button" data-testid="rest-start" onClick={startManually} className={BUTTON}>
              {t.startRest}
            </button>
          </div>
        </div>
      </>
    )
  }

  if (state.phase === 'done')
    return (
      <>
        <PanelSpace panel={panel} />
        <section
          ref={setPanel}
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
      </>
    )

  const sec = timer.remaining()
  return (
    <>
      <PanelSpace panel={panel} />
      <section
        ref={setPanel}
        aria-label={t.region}
        data-testid="rest-timer"
        data-phase={state.phase}
        className={`${PANEL} border-(--gc-border) bg-(--gc-surface)`}
      >
        <div className="flex items-center gap-(--gc-space-2)">
          <div className="flex flex-1 flex-col">
            <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{state.phase === 'paused' ? t.paused : t.resting}</span>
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
      </section>
    </>
  )
}
