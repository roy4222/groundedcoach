import { ChevronLeft, CircleAlert, Upload } from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { PATHS, toPath } from '@/app/paths'
import { useSetting } from '@/app/user'
import { ExercisePicker } from '@/components/figure/ExercisePicker'
import { Figure } from '@/components/figure/Figure'
import figureStrings from '@/components/figure/figure.strings'
import { uploadWithProgress } from '@/lib/api/client'
import { ApiError } from '@/lib/api/errors'
import { useGet } from '@/lib/api/useGet'
import { useJob } from '@/lib/api/useJob'
import { getPendingClip, setPendingClip } from '@/lib/clipStore'
import { useLang, useStrings } from '@/lib/i18n'
import { getSetting, setSetting } from '@/lib/settings'
import {
  DEFAULT_LIMITS,
  canRetrySame,
  checkClip,
  fill,
  formatMB,
  formatSec,
  formatSize,
  loadLimits,
  readDuration,
  typeLabel,
  uploadFailure,
  type Limits,
  type Problem,
  type UploadFailure,
} from './checks'
import { ALERT, ProgressPanel, RETRY, type Phase } from './ProgressPanel'
import strings from './strings'

/** 選好動作（`/upload/:exerciseId`）之後的上傳畫面；沒帶動作（`/upload`）先選動作。 */
export default function UploadPage() {
  const { exerciseId } = useParams()
  const [params] = useSearchParams()
  const legacy = params.get('exercise')
  // 舊網址 `/upload?exercise=x`（ROY-769 之前的連結）轉到 `/upload/x`
  if (legacy) return <Navigate to={toPath(PATHS.upload, { exerciseId: exerciseId ?? legacy })} replace />
  return exerciseId ? <UploadScreen key={exerciseId} exercise={exerciseId} /> : <PickView />
}

/**
 * 寬螢幕（≥ 1024）放得下「小人｜選影片｜進度」三欄：從外殼 40rem 的內容欄往兩邊撐開，最寬 72rem、置中。
 * 用 margin 撐開而不是 transform：小人放大時是 position: fixed，被 transform 包住就放不大。
 */
const PAGE =
  'flex flex-col gap-(--gc-space-6) lg:ml-[calc(50%_-_min(36rem,calc(50vw_-_var(--gc-rail-w)/2_-_2rem)))] lg:w-[min(72rem,calc(100vw_-_var(--gc-rail-w)_-_4rem))]'

function Header({ sub, right }: { sub: ReactNode; right?: ReactNode }) {
  const t = useStrings(strings)
  return (
    <header className="flex items-end justify-between gap-(--gc-space-4)">
      <div className="min-w-0">
        <h1 className="font-num text-[34px] leading-none font-bold tracking-wide uppercase lg:text-[44px]">{t.title}</h1>
        <div className="mt-(--gc-space-2) text-[15px] text-(--gc-muted)">{sub}</div>
      </div>
      {right}
    </header>
  )
}

function PickView() {
  const t = useStrings(strings)
  const navigate = useNavigate()
  return (
    <section className={PAGE} data-testid="upload-pick">
      <Header sub={t.pickIntro} />
      <ExercisePicker onPick={(id) => navigate(toPath(PATHS.upload, { exerciseId: id }))} />
    </section>
  )
}

const WIDE = '(min-width: 1024px)'
function useWide(): boolean {
  return useSyncExternalStore(
    (cb) => {
      const m = matchMedia(WIDE)
      m.addEventListener('change', cb)
      return () => m.removeEventListener('change', cb)
    },
    () => matchMedia(WIDE).matches,
  )
}

type Exercise = z.output<typeof Catalog>['exercises'][number]

/** duration：undefined＝還在讀；null＝讀不出來。fromStore：沿用瀏覽器裡的影片（錄完交棒、失敗重試）。 */
type Clip = { blob: Blob; name: string; duration: number | null | undefined; fromStore: boolean }

type Run =
  | { phase: 'idle' }
  | { phase: 'uploading'; progress: number }
  | { phase: 'analyzing'; jobId: string }
  | { phase: 'upload_failed'; failure: UploadFailure }

/** 跳到報告前停一下，看得到「好了」。 */
const OPEN_REPORT_MS = 800

function isTransient(error: Error): boolean {
  return error instanceof ApiError && (error.code === 'unreachable' || (error.status ?? 0) >= 500)
}

/**
 * 上傳畫面（Spec ROY-754「上傳」）：
 * - 已經同意送雲端（設定 consentCloud，和即時頁共用）：選好檔案、讀完長度、沒擋下就自動上傳，不用再按一次。
 * - 還沒同意：同一頁先勾同意；先選了檔案就等勾了再開始。
 * - 同一頁看上傳進度和每一步（跳過的不列），完成後自動打開報告；失敗顯示原因，可以重選。
 * - 錄影頁交棒或分析中頁「重試」帶 `state.autoStart` 過來時，瀏覽器裡那支影片也照上面的規則自動開始；
 *   其他時候沿用的影片要按「分析這支影片」。已經送出、還在分析的，回來時接著顯示進度。
 */
function UploadScreen({ exercise }: { exercise: string }) {
  const t = useStrings(strings)
  const tf = useStrings(figureStrings)
  const lang = useLang()
  const wide = useWide()
  const navigate = useNavigate()
  const location = useLocation()
  const consent = useSetting('consentCloud')
  const ids = { file: useId(), consent: useId() }
  const catalog = useGet<z.output<typeof Catalog>>('/api/exercises')
  const entry: Exercise | null = catalog.data?.exercises.find((e) => e.id === exercise) ?? null

  const [pending] = useState(getPendingClip)
  const [clip, setClip] = useState<Clip | null>(() =>
    pending && pending.jobId === null ? { blob: pending.blob, name: pending.name, duration: undefined, fromStore: true } : null,
  )
  const [run, setRun] = useState<Run>(() => (pending?.jobId ? { phase: 'analyzing', jobId: pending.jobId } : { phase: 'idle' }))
  /** 這支影片在等：讀完長度、勾了同意就開始。選檔、按「重試」、帶 autoStart 交棒時為 true。 */
  const armed = useRef(Boolean(clip && (location.state as { autoStart?: boolean } | null)?.autoStart))
  const busy = useRef(false)
  // autoStart 只用一次：清掉這筆歷史紀錄上的 state，按上一頁回來時不會又自動送一次
  useEffect(() => {
    if ((location.state as { autoStart?: boolean } | null)?.autoStart)
      navigate({ pathname: location.pathname, search: location.search }, { replace: true, state: null })
  }, [location, navigate])

  const [limitsState, setLimitsState] = useState<{ limits: Limits; fallback: boolean } | null>(null)
  const limits = limitsState?.limits ?? DEFAULT_LIMITS
  const limitsRef = useRef(limits)
  // 離開這頁就中止上傳：不會在背景建出工作
  const uploadCtl = useRef<AbortController | null>(null)
  useEffect(() => () => uploadCtl.current?.abort(), [])

  useEffect(() => {
    const ctl = new AbortController()
    loadLimits(ctl.signal).then((l) => {
      limitsRef.current = l.limits
      setLimitsState(l)
    }, () => {})
    return () => ctl.abort()
  }, [])

  const jobId = run.phase === 'analyzing' ? run.jobId : null
  const { job, error: pollError } = useJob(jobId)
  const sessionId = job?.state === 'done' ? job.session_id : null
  useEffect(() => {
    if (!sessionId) return
    const timer = setTimeout(() => navigate(toPath(PATHS.report, { sessionId })), OPEN_REPORT_MS)
    return () => clearTimeout(timer)
  }, [sessionId, navigate])

  /** 守門都過了就上傳；不合（大小、長度、類型、沒同意）就不呼叫上傳。只用到 ref 與設定，不跟著渲染換新。 */
  const start = useCallback(async (c: Clip) => {
    if (busy.current || c.duration === undefined) return
    if (checkClip(c.blob, c.duration, getSetting('consentCloud'), limitsRef.current).length > 0) return
    busy.current = true
    armed.current = false
    setRun({ phase: 'uploading', progress: 0 })
    const ctl = new AbortController()
    uploadCtl.current = ctl
    try {
      const { job_id } = await uploadWithProgress(
        c.blob,
        { exercise, user_id: getSetting('userId'), lang: getSetting('lang'), consent_cloud: true },
        (progress) => ctl.signal.aborted || setRun({ phase: 'uploading', progress }),
        ctl.signal,
      )
      if (ctl.signal.aborted) return
      // 記下工作：離開再回來接著看進度；完成時影片對到 session（分析畫面回放用）
      setPendingClip(c.blob, { name: c.name, exercise, jobId: job_id })
      setRun({ phase: 'analyzing', jobId: job_id })
    } catch (error) {
      if (ctl.signal.aborted) return
      setRun({ phase: 'upload_failed', failure: uploadFailure(error) })
    } finally {
      busy.current = false
    }
  }, [exercise])

  // 讀影片長度；讀完若這支在等，就試著開始
  useEffect(() => {
    if (!clip || clip.duration !== undefined) return
    let alive = true
    void readDuration(clip.blob).then((duration) => {
      if (!alive) return
      const read = { ...clip, duration }
      setClip((c) => (c && c.blob === clip.blob ? read : c))
      if (armed.current) void start(read)
    })
    return () => {
      alive = false
    }
  }, [clip, start])

  const finished = job?.state === 'done' || job?.state === 'failed'
  const pollStopped = pollError !== null && !isTransient(pollError)
  // 讀不到這個工作（找不到、格式不合）：瀏覽器記的 jobId 清掉，下次回來不會又卡在同一個錯；影片留著給重試
  useEffect(() => {
    const kept = getPendingClip()
    if (pollStopped && kept && kept.jobId === jobId) setPendingClip(kept.blob, { name: kept.name, exercise: kept.exercise })
  }, [pollStopped, jobId])
  const working = run.phase === 'uploading' || (run.phase === 'analyzing' && !finished && !pollStopped)
  const reading = clip !== null && clip.duration === undefined
  const problems: Problem[] = clip && !reading && !working ? checkClip(clip.blob, clip.duration ?? null, consent, limits) : []

  function pickFile(file: File) {
    armed.current = true
    if (run.phase !== 'analyzing' || finished || pollStopped) setRun({ phase: 'idle' })
    setClip({ blob: file, name: file.name, duration: undefined, fromStore: false })
  }

  function agree(checked: boolean) {
    setSetting('consentCloud', checked)
    if (checked && armed.current && clip && clip.duration !== undefined) void start(clip)
  }

  function retry() {
    if (!clip) return
    armed.current = true
    void start(clip)
  }

  const phase: Phase =
    run.phase === 'uploading'
      ? 'uploading'
      : run.phase === 'upload_failed' || job?.state === 'failed' || (run.phase === 'analyzing' && pollStopped)
        ? 'failed'
        : job?.state === 'done'
          ? 'done'
          : run.phase === 'analyzing'
            ? 'analyzing'
            : 'idle'
  const types = limits.accepted_types.map(typeLabel).join(', ')
  const views = entry?.camera?.views.map((v) => tf[`view_${v}`]).join(tf.viewSep)
  const showStart = clip?.fromStore && !reading && !working && run.phase === 'idle'

  return (
    <section className={PAGE}>
      <Header
        sub={
          <p data-testid="exercise" data-exercise={exercise} className="font-semibold text-(--gc-fg)">
            {entry ? entry.name[lang] : catalog.loading ? '…' : exercise}
          </p>
        }
        right={
          <Link
            to={toPath(PATHS.upload)}
            className="flex min-h-(--gc-tap) shrink-0 items-center gap-(--gc-space-1) text-(length:--gc-text-sm) text-(--gc-muted) hover:text-(--gc-fg)"
          >
            <ChevronLeft aria-hidden className="size-4" />
            {t.changeExercise}
          </Link>
        }
      />

      <div className="grid grid-cols-[auto_minmax(0,1fr)] gap-(--gc-space-4) lg:grid-cols-[17rem_minmax(0,1fr)_21rem] lg:gap-(--gc-space-6)">
        <figure className="flex flex-col items-center gap-(--gc-space-2) lg:row-span-2">
          <Figure exerciseId={entry?.motion_id ?? exercise} size={wide ? 240 : 104} />
          <figcaption className="text-center text-(length:--gc-text-xs) text-(--gc-muted)">
            {t.figure}
            {views && <span className="hidden lg:block">{fill(t.filmFrom, { views })}</span>}
          </figcaption>
        </figure>

        <div className="flex min-w-0 flex-col gap-(--gc-space-2)">
          <label
            htmlFor={ids.file}
            data-testid="drop-zone"
            aria-disabled={working || undefined}
            className={`flex min-h-32 flex-1 flex-col items-center justify-center gap-(--gc-space-2) rounded-(--gc-radius) border-2 border-dashed border-(--gc-accent)/60 bg-(--gc-panel) p-(--gc-space-4) text-center lg:min-h-64 ${
              working ? 'cursor-not-allowed opacity-60' : 'cursor-pointer hover:border-(--gc-accent) hover:bg-(--gc-fg)/5'
            }`}
          >
            <Upload aria-hidden className="size-8 text-(--gc-accent) lg:size-10" />
            <span className="text-(length:--gc-text-lg) font-semibold lg:text-(length:--gc-text-xl)">{clip ? t.pickAnother : t.pick}</span>
            <span className="hidden text-(length:--gc-text-sm) text-(--gc-muted) sm:block">{consent ? t.pickHint : t.pickHintConsent}</span>
          </label>
          {/* 不加 capture：iOS 會改成相機直接錄、而且只有 480×360（WebKit bug 197216） */}
          <input
            id={ids.file}
            type="file"
            accept="video/*"
            className="sr-only"
            disabled={working}
            onChange={(e) => {
              const file = e.currentTarget.files?.[0]
              e.currentTarget.value = '' // 同一支檔案再選一次也要觸發（失敗後重選）
              if (file) pickFile(file)
            }}
          />
        </div>

        <div className="col-span-2 flex min-w-0 flex-col gap-(--gc-space-3) lg:col-span-1 lg:col-start-2">
          <p className="text-(length:--gc-text-sm) text-(--gc-muted) sm:hidden">{consent ? t.pickHint : t.pickHintConsent}</p>
          <p className="text-(length:--gc-text-xs) text-(--gc-muted)" data-testid="limits">
            {fill(t.limits, { mb: formatMB(limits.max_bytes), sec: formatSec(limits.max_duration_sec), types })}
          </p>
          {limitsState?.fallback && (
            <p className="text-(length:--gc-text-xs) text-(--gc-status-fix)" data-testid="limits-fallback">
              {t.limitsFallback}
            </p>
          )}

          {clip && (
            <div className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)" data-testid="picked">
              {clip.fromStore && <p className="text-(--gc-muted)">{t.pendingClip}</p>}
              <p className="font-medium wrap-anywhere">
                {typeof clip.duration === 'number'
                  ? fill(t.pickedDuration, { name: clip.name, size: formatSize(clip.blob.size), sec: formatSec(clip.duration) })
                  : fill(t.picked, { name: clip.name, size: formatSize(clip.blob.size) })}
              </p>
              {reading && <p className="text-(--gc-muted)">{t.checking}</p>}
              {clip.duration === null && (
                <p className="text-(--gc-muted)" data-testid="duration-unknown">
                  {t.durationUnknown}
                </p>
              )}
              {showStart && (
                <button
                  type="button"
                  onClick={retry}
                  className="mt-(--gc-space-1) min-h-(--gc-tap) self-start rounded-(--gc-radius) bg-(--gc-accent) px-(--gc-space-4) font-semibold text-(--gc-accent-fg)"
                >
                  {t.start}
                </button>
              )}
            </div>
          )}

          {/* 同意記在瀏覽器（consentCloud，即時頁共用）：勾過之後只留這一列，取消勾選＝撤回 */}
          <section
            aria-labelledby={`${ids.consent}-title`}
            data-testid="consent"
            data-consent={consent}
            className={`flex flex-col gap-(--gc-space-2) rounded-(--gc-radius) ${
              consent ? '' : 'border border-(--gc-accent) bg-(--gc-panel) p-(--gc-space-4)'
            }`}
          >
            <h2 id={`${ids.consent}-title`} className={consent ? 'sr-only' : 'font-semibold'}>
              {t.consentTitle}
            </h2>
            {!consent && (
              <ul className="flex list-disc flex-col gap-(--gc-space-1) pl-(--gc-space-6) text-(length:--gc-text-sm)" data-testid="consent-notice">
                <li>{t.consent1}</li>
                <li>{t.consent2}</li>
                <li>{t.consent3}</li>
                <li>{t.consent4}</li>
                <li>{t.consent5}</li>
              </ul>
            )}
            <label htmlFor={ids.consent} className="flex min-h-(--gc-tap) cursor-pointer items-start gap-(--gc-space-3)">
              <input
                id={ids.consent}
                type="checkbox"
                checked={consent}
                disabled={working}
                onChange={(e) => agree(e.currentTarget.checked)}
                className="mt-1 size-5 shrink-0 accent-(--gc-accent)"
              />
              <span className={`text-(length:--gc-text-sm) ${consent ? 'text-(--gc-muted)' : 'font-medium'}`}>{t.consentCheck}</span>
            </label>
          </section>

          {problems.length > 0 && (
            <div role="alert" data-testid="problems" className={ALERT}>
              <p className="flex items-center gap-(--gc-space-2) font-semibold">
                <CircleAlert aria-hidden className="size-5 shrink-0" />
                {t.blockedTitle}
              </p>
              <ul className="flex list-disc flex-col gap-(--gc-space-1) pl-(--gc-space-6)">
                {problems.map((p) => (
                  <li key={p.kind} data-problem={p.kind}>
                    {problemText(t, p)}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div className="col-span-2 min-w-0 lg:col-span-1 lg:col-start-3 lg:row-span-2 lg:row-start-1">
          <ProgressPanel
            phase={phase}
            upload={run.phase === 'uploading' ? run.progress : null}
            job={job}
            pollError={pollError && !finished ? { retrying: !pollStopped, detail: pollError.message } : null}
            onRetry={clip ? retry : undefined}
          >
            {run.phase === 'upload_failed' && (
              <UploadFailed failure={run.failure} limits={limits} exercise={exercise} onRetry={clip && canRetrySame(run.failure) ? retry : undefined} />
            )}
          </ProgressPanel>
        </div>
      </div>
    </section>
  )
}

function UploadFailed({ failure, limits, exercise, onRetry }: { failure: UploadFailure; limits: Limits; exercise: string; onRetry?: () => void }) {
  const t = useStrings(strings)
  return (
    <div role="alert" data-testid="upload-failure" data-failure={failure.kind} className={ALERT}>
      <p className="flex items-center gap-(--gc-space-2) font-semibold">
        <CircleAlert aria-hidden className="size-5 shrink-0" />
        {t.failedTitle}
      </p>
      <p>{failureText(t, failure, limits)}</p>
      {'detail' in failure && <p className="text-(length:--gc-text-xs) break-all text-(--gc-muted)">{failure.detail}</p>}
      {failure.kind === 'unsupported_codec' && (
        // 改用即時頁錄（P0-5）：舊的 /capture 不在導覽裡了；即時頁一組做完自動錄好送 AI 教練
        <Link to={toPath(PATHS.live, { exerciseId: exercise })} className="font-semibold text-(--gc-accent) underline">
          {t.recordInstead}
        </Link>
      )}
      <p className="text-(--gc-muted)">{t.repick}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className={RETRY}>
          {t.retry}
        </button>
      )}
    </div>
  )
}

type T = Record<keyof (typeof strings)['en'], string>

function problemText(t: T, p: Problem): string {
  switch (p.kind) {
    case 'too_large':
      return fill(t.problem_too_large, { mb: formatMB(p.bytes, 'up'), max: formatMB(p.max) })
    case 'too_long':
      return fill(t.problem_too_long, { sec: formatSec(p.sec, 'up'), max: formatSec(p.max) })
    case 'bad_type':
      return fill(t.problem_bad_type, { type: p.type, types: p.accepted.map(typeLabel).join(', ') })
    case 'no_consent':
      return t.problem_no_consent
  }
}

function failureText(t: T, f: UploadFailure, limits: Limits): string {
  const max = { mb: formatMB(limits.max_bytes), sec: formatSec(limits.max_duration_sec) }
  switch (f.kind) {
    case 'too_large':
      return fill(t.fail_too_large, { max: max.mb })
    case 'too_long':
      return fill(t.fail_too_long, { max: max.sec })
    default:
      return t[`fail_${f.kind}`]
  }
}
