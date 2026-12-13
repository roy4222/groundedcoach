import { CircleAlert, Upload } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { useSetting } from '@/app/user'
import { uploadWithProgress } from '@/lib/api/client'
import { getPendingClip, setPendingClip } from '@/lib/clipStore'
import { useLang, useStrings } from '@/lib/i18n'
import {
  DEFAULT_LIMITS,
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
import strings from './strings'

/** 網址沒帶動作時用的動作（目前只有彎舉走得完整條流程）。 */
const DEFAULT_EXERCISE = 'bicep_curl'

/** duration：undefined＝還在讀；null＝讀不出來。exercise：沿用的影片記的動作（新選的檔是 null）。 */
type Clip = { blob: Blob; name: string; duration: number | null | undefined; fromStore: boolean; exercise: string | null }

/** 舊網址 `/upload?exercise=x`（ROY-769 之前的連結）轉到 `/upload/x`。 */
export default function UploadPage() {
  const { exerciseId } = useParams()
  const [params] = useSearchParams()
  const legacy = params.get('exercise')
  if (legacy) return <Navigate to={toPath(PATHS.upload, { exerciseId: exerciseId ?? legacy })} replace />
  return <UploadScreen exerciseId={exerciseId} />
}

function UploadScreen({ exerciseId }: { exerciseId: string | undefined }) {
  const t = useStrings(strings)
  const lang = useLang()
  const userId = useSetting('userId')
  const navigate = useNavigate()
  const ids = { file: useId(), consent: useId() }

  // 錄影頁（D8a6）交棒、或分析失敗回來重試：還沒送出的影片已經在記憶體裡。
  // 已經送出、還在分析的不沿用（免得同一支傳兩次），改給一個看進度的連結。
  const [pending] = useState(getPendingClip)
  const runningJobId = pending?.jobId ?? null
  const [clip, setClip] = useState<Clip | null>(() =>
    pending && pending.jobId === null
      ? { blob: pending.blob, name: pending.name, duration: undefined, fromStore: true, exercise: pending.exercise }
      : null,
  )
  const exercise = exerciseId ?? clip?.exercise ?? DEFAULT_EXERCISE

  const [limitsState, setLimitsState] = useState<{ limits: Limits; fallback: boolean } | null>(null)
  const limits = limitsState?.limits ?? DEFAULT_LIMITS
  const [consent, setConsent] = useState(false)
  const [attempted, setAttempted] = useState(false)
  const [progress, setProgress] = useState<number | null>(null)
  const [failure, setFailure] = useState<UploadFailure | null>(null)
  // 離開這頁就中止上傳：不會在別的畫面突然被轉到分析中，也不會在背景建出工作
  const uploadCtl = useRef<AbortController | null>(null)
  useEffect(() => () => uploadCtl.current?.abort(), [])

  useEffect(() => {
    const ctl = new AbortController()
    loadLimits(ctl.signal).then(setLimitsState, () => {})
    return () => ctl.abort()
  }, [])

  useEffect(() => {
    if (!clip || clip.duration !== undefined) return
    let alive = true
    void readDuration(clip.blob).then((duration) => {
      if (alive) setClip((c) => (c && c.blob === clip.blob ? { ...c, duration } : c))
    })
    return () => {
      alive = false
    }
  }, [clip])

  const reading = clip !== null && clip.duration === undefined
  // 檔案的問題選了就顯示；沒勾同意等按了送出才提醒
  const problems: Problem[] =
    clip && !reading
      ? checkClip(clip.blob, clip.duration ?? null, consent, limits).filter((p) => attempted || p.kind !== 'no_consent')
      : []
  const uploading = progress !== null

  async function submit(event: FormEvent) {
    event.preventDefault()
    setAttempted(true)
    setFailure(null)
    // 守門在這裡：有任何不合就不呼叫上傳（不只是把按鈕變灰）
    if (!clip || clip.duration === undefined || uploading) return
    if (checkClip(clip.blob, clip.duration, consent, limits).length > 0) return

    setProgress(0)
    setPendingClip(clip.blob, { name: clip.name, exercise })
    const ctl = new AbortController()
    uploadCtl.current = ctl
    try {
      const { job_id } = await uploadWithProgress(
        clip.blob,
        { exercise, user_id: userId, lang, consent_cloud: true },
        setProgress,
        ctl.signal,
      )
      if (ctl.signal.aborted) return
      setPendingClip(clip.blob, { name: clip.name, exercise, jobId: job_id })
      navigate(toPath(PATHS.job, { jobId: job_id }))
    } catch (error) {
      if (ctl.signal.aborted) return
      setFailure(uploadFailure(error))
      setProgress(null)
    }
  }

  const pct = Math.round((progress ?? 0) * 100)
  const types = limits.accepted_types.map(typeLabel).join(', ')

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-(--gc-space-6)">
      <header className="flex flex-col gap-(--gc-space-2)">
        <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
        <p className="text-(--gc-muted)">{t.intro}</p>
        <p className="text-(length:--gc-text-sm)" data-testid="exercise">
          {fill(t.exercise, { exercise })}
        </p>
        <p className="text-(length:--gc-text-sm) text-(--gc-muted)" data-testid="limits">
          {fill(t.limits, { mb: formatMB(limits.max_bytes), sec: formatSec(limits.max_duration_sec), types })}
        </p>
        {limitsState?.fallback && (
          <p className="text-(length:--gc-text-sm) text-(--gc-status-fix)" data-testid="limits-fallback">
            {t.limitsFallback}
          </p>
        )}
      </header>

      <section className="flex flex-col gap-(--gc-space-2)">
        <label
          htmlFor={ids.file}
          className="flex min-h-(--gc-tap) cursor-pointer items-center justify-center gap-(--gc-space-2) rounded-(--gc-radius) border border-dashed border-(--gc-accent) bg-(--gc-surface) p-(--gc-space-4) font-semibold text-(--gc-accent)"
        >
          <Upload aria-hidden className="size-5" />
          {t.pick}
        </label>
        {/* 不加 capture：iOS 會改成相機直接錄、而且只有 480×360（WebKit bug 197216） */}
        <input
          id={ids.file}
          type="file"
          accept="video/*"
          className="sr-only"
          disabled={uploading}
          onChange={(e) => {
            const file = e.currentTarget.files?.[0]
            if (!file) return
            setClip({ blob: file, name: file.name, duration: undefined, fromStore: false, exercise: null })
            setFailure(null)
          }}
        />
        <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.pickHint}</p>
        {runningJobId && !clip && (
          <p className="text-(length:--gc-text-sm)" data-testid="running-job">
            {t.runningJob}{' '}
            <Link to={toPath(PATHS.job, { jobId: runningJobId })} className="font-semibold text-(--gc-accent) underline">
              {t.runningJobLink}
            </Link>
          </p>
        )}
        {clip && (
          <div className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)" data-testid="picked">
            {clip.fromStore && <p>{t.pendingClip}</p>}
            <p className="font-medium break-all">
              {typeof clip.duration === 'number'
                ? fill(t.pickedDuration, {
                    name: clip.name,
                    size: formatSize(clip.blob.size),
                    sec: formatSec(clip.duration),
                  })
                : fill(t.picked, { name: clip.name, size: formatSize(clip.blob.size) })}
            </p>
            {reading && <p className="text-(--gc-muted)">{t.checking}</p>}
            {clip.duration === null && (
              <p className="text-(--gc-muted)" data-testid="duration-unknown">
                {t.durationUnknown}
              </p>
            )}
          </div>
        )}
      </section>

      <section
        aria-labelledby={`${ids.consent}-title`}
        className="flex flex-col gap-(--gc-space-3) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-4)"
      >
        <h2 id={`${ids.consent}-title`} className="font-semibold">
          {t.consentTitle}
        </h2>
        <ul className="flex list-disc flex-col gap-(--gc-space-1) pl-(--gc-space-6) text-(length:--gc-text-sm)" data-testid="consent-notice">
          <li>{t.consent1}</li>
          <li>{t.consent2}</li>
          <li>{t.consent3}</li>
          <li>{t.consent4}</li>
          <li>{t.consent5}</li>
        </ul>
        <label htmlFor={ids.consent} className="flex min-h-(--gc-tap) cursor-pointer items-start gap-(--gc-space-3)">
          <input
            id={ids.consent}
            type="checkbox"
            checked={consent}
            disabled={uploading}
            onChange={(e) => setConsent(e.currentTarget.checked)}
            className="mt-1 size-5 accent-(--gc-accent)"
          />
          <span className="text-(length:--gc-text-sm) font-medium">{t.consentCheck}</span>
        </label>
      </section>

      {(problems.length > 0 || (attempted && !clip)) && (
        <div role="alert" data-testid="problems" className={ALERT}>
          <p className="flex items-center gap-(--gc-space-2) font-semibold">
            <CircleAlert aria-hidden className="size-5 shrink-0" />
            {t.blockedTitle}
          </p>
          <ul className="flex list-disc flex-col gap-(--gc-space-1) pl-(--gc-space-6)">
            {!clip && <li data-problem="no_file">{t.problem_no_file}</li>}
            {problems.map((p) => (
              <li key={p.kind} data-problem={p.kind}>
                {problemText(t, p)}
              </li>
            ))}
          </ul>
        </div>
      )}

      {failure && (
        <div role="alert" data-testid="upload-failure" data-failure={failure.kind} className={ALERT}>
          <p className="flex items-center gap-(--gc-space-2) font-semibold">
            <CircleAlert aria-hidden className="size-5 shrink-0" />
            {t.failedTitle}
          </p>
          <p>{failureText(t, failure, limits)}</p>
          {'detail' in failure && <p className="text-(length:--gc-text-xs) break-all text-(--gc-muted)">{failure.detail}</p>}
          {failure.kind === 'unsupported_codec' && (
            <Link to={PATHS.capture} className="font-semibold text-(--gc-accent) underline">
              {t.recordInstead}
            </Link>
          )}
        </div>
      )}

      {uploading && (
        <div className="flex flex-col gap-(--gc-space-2)">
          <p className="text-(length:--gc-text-sm)" aria-live="polite">
            {fill(t.uploading, { pct })}
          </p>
          <progress
            max={100}
            value={pct}
            aria-valuenow={pct}
            aria-label={t.uploadLabel}
            data-testid="upload-progress"
            className="h-2 w-full accent-(--gc-accent)"
          />
        </div>
      )}

      {/* 讀長度時先停用（不然按了沒反應）；真正的守門在 submit 裡 */}
      <button
        type="submit"
        disabled={uploading || reading}
        className="min-h-(--gc-tap) rounded-(--gc-radius) bg-(--gc-accent) px-(--gc-space-4) font-semibold text-(--gc-accent-fg) disabled:opacity-60"
      >
        {t.submit}
      </button>
    </form>
  )
}

const ALERT =
  'flex flex-col gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-4) text-(length:--gc-text-sm) text-(--gc-fg)'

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
