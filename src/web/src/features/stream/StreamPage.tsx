/**
 * 伺服器串流頁（ROY-619）：用這台電腦的鏡頭，照 Pi 用的同一套協定（C1f 的 WebSocket＋JPEG）把畫面送到後端，
 * 畫面上只顯示後端回傳的結果：連線狀態、骨架（17 點 COCO）、即時次數、每組結果與報告連結、錯誤。
 * 瀏覽器這邊不跑姿勢模型、不數次數（那是即時頁）。連線細節在 `connection.ts`，事件怎麼疊在 `state.ts`。
 * - `/stream` 沒帶動作：選動作（目錄 GET /api/exercises，同即時頁）。`/stream/:exerciseId`：串流。
 * - 版面：狀態列、鏡頭畫面、按鈕由上往下排，按鈕不疊在畫面上；畫面用 contain，不裁切。
 */
import { ChevronLeft, Radio } from 'lucide-react'
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { PATHS, toPath } from '@/app/paths'
import { ensureUserId, useSetting } from '@/app/user'
import { ExercisePicker } from '@/components/figure/ExercisePicker'
import { Stage } from '@/components/hud/Stage'
import { useGet } from '@/lib/api/useGet'
import { useLang, useStrings } from '@/lib/i18n'
import { MAX_RETRIES, StreamConnection, type Problem, type StreamSnapshot } from './connection'
import type { ConnStatus, SetResult } from './state'
import strings, { fill } from './strings'

type T = Record<keyof typeof strings.en, string>

export default function StreamPage() {
  const { exerciseId } = useParams()
  const lang = useLang()
  const { data, error } = useGet<z.output<typeof Catalog>>('/api/exercises')
  if (!exerciseId) return <PickView />
  const entry = data?.exercises.find((e) => e.id === exerciseId && e.status === 'available')
  // 目錄裡沒有（或還不能練）的動作：回到選動作。目錄讀不到時照樣讓人試，後端會擋不認得的動作。
  if (data && !entry) return <PickView />
  return <StreamView key={exerciseId} exercise={exerciseId} name={entry?.name[lang] ?? (error ? '' : null)} />
}

function PickView() {
  const t = useStrings(strings)
  const navigate = useNavigate()
  return (
    <section data-testid="stream-pick" className="flex flex-col gap-(--gc-space-4)">
      <header>
        <h1 className="font-num text-[44px] leading-none font-bold tracking-wide uppercase">{t.pickTitle}</h1>
        <p className="mt-2 text-(--gc-muted)">{t.pickIntro}</p>
        <PiNote t={t} />
      </header>
      <ExercisePicker onPick={(id) => navigate(toPath(PATHS.stream, { exerciseId: id }))} />
    </section>
  )
}

function PiNote({ t }: { t: T }) {
  return (
    <p data-testid="stream-pi-note" className="mt-2 flex items-center gap-(--gc-space-2) text-(length:--gc-text-sm) text-(--gc-muted)">
      <Radio aria-hidden className="size-4 shrink-0" />
      {t.piNote}
    </p>
  )
}

const DOT: Record<ConnStatus, string> = {
  idle: 'bg-(--gc-unknown)',
  connecting: 'bg-(--gc-accent) animate-pulse',
  live: 'bg-(--gc-ok)',
  stalled: 'bg-(--gc-fix)',
  disconnected: 'bg-(--gc-fix) animate-pulse',
  closed: 'bg-(--gc-unknown)',
}
const BUTTON = 'min-h-(--gc-tap) rounded-full px-(--gc-space-6) font-semibold disabled:opacity-40'

/** name：目錄裡的動作名；null＝目錄還在讀，空字串＝讀不到（顯示「這個動作」）。 */
function StreamView({ exercise, name }: { exercise: string; name: string | null }) {
  const t = useStrings(strings)
  const lang = useLang()
  const mode = useSetting('mode')
  const [conn] = useState(() => new StreamConnection({ exercise, userId: ensureUserId() }))
  useEffect(() => () => conn.dispose(), [conn])
  const s = useSyncExternalStore(conn.subscribe, conn.getSnapshot)
  // 合約的點是 [y, x, score]；舞台要 {x, y, vis}
  const points = useMemo(() => s.kp?.map(([y, x, vis]) => ({ x, y, vis })) ?? null, [s.kp])
  const aspect = useMemo(() => {
    const { width, height } = s.camera?.getVideoTracks()[0]?.getSettings() ?? {}
    return width && height ? `${width} / ${height}` : '16 / 9'
  }, [s.camera])
  const running = s.status === 'connecting' || s.status === 'live' || s.status === 'stalled' || s.status === 'disconnected'
  const canEndSet = (s.status === 'live' || s.status === 'stalled') && s.count > 0

  return (
    <section
      data-testid="stream-page"
      data-status={s.status}
      data-sent={s.sent}
      data-invalid={s.invalid}
      data-events={JSON.stringify(s.seen)}
      className="flex flex-col gap-(--gc-space-4)"
    >
      <header className="flex flex-col gap-(--gc-space-1)">
        <Link to={toPath(PATHS.stream)} className="-ml-1 flex w-fit items-center gap-1 text-(length:--gc-text-sm) text-(--gc-muted) hover:text-(--gc-fg)">
          <ChevronLeft aria-hidden className="size-4" /> {t.changeExercise}
        </Link>
        <h1 className="font-num text-[36px] leading-none font-bold tracking-wide uppercase">{t.title}</h1>
        {name !== null && <p className="text-(length:--gc-text-lg) font-semibold">{name || t.thisExercise}</p>}
        <p className="text-(--gc-muted)">{t.intro}</p>
        <PiNote t={t} />
      </header>

      {mode !== 'live' && (
        <p role="note" data-testid="stream-need-live" className="rounded-(--gc-radius) border border-(--gc-fix)/50 px-(--gc-space-3) py-(--gc-space-2) text-(length:--gc-text-sm)">
          {t.needLive}{' '}
          <Link to={PATHS.settings} className="font-semibold text-(--gc-accent) underline-offset-2 hover:underline">
            {t.toSettings}
          </Link>
        </p>
      )}

      <div className="flex items-end justify-between gap-(--gc-space-3)">
        <div className="flex flex-col gap-(--gc-space-1)">
          <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.statusLabel}</span>
          <span className="inline-flex items-center gap-(--gc-space-2) font-semibold">
            <span aria-hidden className={`size-2.5 shrink-0 rounded-full ${DOT[s.status]}`} />
            <span role="status" data-testid="stream-status" data-status={s.status}>
              {t[`st_${s.status}`]}
            </span>
          </span>
          {s.status === 'disconnected' && s.retry > 0 && <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{fill(t.retrying, { n: s.retry, max: MAX_RETRIES })}</span>}
          {s.status === 'stalled' && <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.stageStalled}</span>}
        </div>
        <div className="flex flex-col items-end">
          <span className="text-(length:--gc-text-xs) text-(--gc-muted)">
            {fill(t.setNow, { set: s.set })} · {t.repsLabel}
          </span>
          <span data-testid="stream-count" className="font-num text-[48px] leading-none font-bold tabular-nums">
            {s.count}
          </span>
        </div>
      </div>

      {/* 框照鏡頭的長寬比；太高（直的畫面）就限高，contain 讓整個畫面都看得到 */}
      <div data-testid="stream-stage" data-kp={s.kp?.length ?? 0} className="max-h-[70dvh] w-full" style={{ aspectRatio: aspect }}>
        <Stage points={points} skeleton="coco17" mirror videoRef={conn.setVideo} className="size-full rounded-(--gc-radius)">
          {!s.camera && <p className="absolute inset-x-4 top-1/2 -translate-y-1/2 text-center text-(length:--gc-text-sm) text-(--gc-muted)">{t.stageIdle}</p>}
        </Stage>
      </div>

      <div className="flex flex-wrap gap-(--gc-space-2)">
        {!running ? (
          <button type="button" onClick={() => void conn.start()} className={`${BUTTON} bg-(--gc-accent) text-(--gc-accent-fg)`}>
            {t.start}
          </button>
        ) : (
          <>
            <button type="button" disabled={!canEndSet} onClick={() => conn.endSet()} className={`${BUTTON} bg-(--gc-fg) text-(--gc-stage)`}>
              {t.endSet}
            </button>
            <button type="button" onClick={() => void conn.stop()} className={`${BUTTON} border border-current/25`}>
              {t.stop}
            </button>
          </>
        )}
      </div>

      <Messages t={t} s={s} lang={lang} />
      {s.sets.length > 0 && (
        <section aria-labelledby="stream-sets-title" className="flex flex-col gap-(--gc-space-2)">
          <h2 id="stream-sets-title" className="font-semibold">
            {t.setsTitle}
          </h2>
          <ul data-testid="stream-sets" className="flex flex-col gap-(--gc-space-2)">
            {[...s.sets].reverse().map((x) => (
              <SetRow key={`${x.set}-${x.sessionId ?? ''}`} t={t} x={x} ended={s.status === 'closed'} />
            ))}
          </ul>
        </section>
      )}
      <p data-testid="stream-stats" className="text-(length:--gc-text-xs) text-(--gc-muted) tabular-nums">
        {fill(t.statsSent, { sent: s.sent })}
        {s.stats && ` · ${fill(t.statsServer, { received: s.stats.received, fps: s.stats.fps.toFixed(1), dropped: s.stats.dropped })}`}
      </p>
    </section>
  )
}

const KNOWN_HTTP = ['unauthorized', 'bad_request', 'not_found', 'unreachable', 'contract'] as const
const isKnownHttp = (code: string): code is (typeof KNOWN_HTTP)[number] => (KNOWN_HTTP as readonly string[]).includes(code)

function problemText(t: T, p: Problem): string {
  if (p.kind === 'camera') return t[`camErr_${p.camera}`]
  if (p.kind === 'ws') return t[`ws_${p.reason}`]
  return isKnownHttp(p.code) ? t[`http_${p.code}`] : fill(t.http_other, { status: p.status ?? '—' })
}

/** 開不起來的原因、這一場怎麼結束、不斷線的錯誤、最新的重大錯誤提示。 */
function Messages({ t, s, lang }: { t: T; s: StreamSnapshot; lang: 'en' | 'zh' }) {
  const box = 'rounded-(--gc-radius) px-(--gc-space-3) py-(--gc-space-2) text-(length:--gc-text-sm)'
  return (
    <>
      {s.problem && (
        <p role="alert" data-testid="stream-problem" className={`${box} bg-(--gc-status-fix-bg) text-(--gc-status-fix)`}>
          {problemText(t, s.problem)}
        </p>
      )}
      {s.closed && (
        <p data-testid="stream-closed" className={`${box} border border-(--gc-border)`}>
          {t[`cl_${s.closed}`]}
        </p>
      )}
      {s.error && (
        <p role="status" data-testid="stream-error" data-code={s.error} className={`${box} bg-(--gc-status-fix-bg) text-(--gc-status-fix)`}>
          {t[`err_${s.error}`]}
        </p>
      )}
      {s.cue && (
        <p data-testid="stream-cue" className={`${box} border border-(--gc-fix)/60`}>
          {fill(t.cue, { rep: s.cue.rep, text: s.cue.text[lang] })}
        </p>
      )}
    </>
  )
}

function SetRow({ t, x, ended }: { t: T; x: SetResult; ended: boolean }) {
  const line = x.count === null ? fill(t.setLineNoCount, { set: x.set }) : fill(t.setLine, { set: x.set, n: x.count })
  return (
    <li
      data-testid="stream-set"
      data-set={x.set}
      data-session={x.sessionId ?? ''}
      className="flex flex-wrap items-baseline justify-between gap-x-(--gc-space-3) gap-y-(--gc-space-1) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-3) py-(--gc-space-2)"
    >
      <span>
        <span className="font-semibold">{line}</span>
        {x.ending && <span className="text-(length:--gc-text-sm) text-(--gc-muted)"> · {t[`end_${x.ending}`]}</span>}
      </span>
      {x.sessionId &&
        (x.report ? (
          <Link data-testid="stream-report" to={toPath(PATHS.report, { sessionId: x.sessionId })} className="font-semibold text-(--gc-accent) underline-offset-2 hover:underline">
            {t.seeReport}
          </Link>
        ) : ended ? (
          <Link to={PATHS.history} className="text-(length:--gc-text-sm) text-(--gc-muted) underline underline-offset-2">
            {t.reportLater}
          </Link>
        ) : (
          <span className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.reportPending}</span>
        ))}
    </li>
  )
}
