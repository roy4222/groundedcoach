import { CircleAlert, LoaderCircle, WifiOff } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { ProgressLog, errorLabel, stageName } from '@/components/ProgressLog'
import progressStrings from '@/components/ProgressLog.strings'
import { useJob, type Job } from '@/lib/api/useJob'
import { getPendingClip } from '@/lib/clipStore'
import { useLang, useStrings } from '@/lib/i18n'
import { describeJobError, fill, type JobError } from './status'
import strings from './strings'

/**
 * 分析中畫面：每秒輪詢 `GET /api/jobs/{job_id}`，步驟清單照回應畫（ProgressLog）。
 * 完成 → 轉到分析畫面；失敗 → 哪一步、原因、重試；連不上 → 顯示錯誤（不無限轉圈）、可重新連線。
 */
export default function JobPage() {
  const { jobId = '' } = useParams()
  // 重新連線＝換 key 重新掛載，useJob 重新開始輪詢
  const [attempt, setAttempt] = useState(0)
  return <JobView key={`${jobId}#${attempt}`} jobId={jobId} onReconnect={() => setAttempt((n) => n + 1)} />
}

function JobView({ jobId, onReconnect }: { jobId: string; onReconnect: () => void }) {
  const t = useStrings(strings)
  const { job, error } = useJob(jobId)
  const navigate = useNavigate()
  const sessionId = job?.state === 'done' ? job.session_id : null

  // replace：從分析畫面按上一頁不會回到這裡又被轉走
  useEffect(() => {
    if (sessionId) navigate(toPath(PATHS.report, { sessionId }), { replace: true })
  }, [sessionId, navigate])

  const problem = error ? describeJobError(error) : null
  return (
    <section className="flex flex-col gap-(--gc-space-4)">
      <header className="flex flex-col gap-(--gc-space-1)">
        <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
        <p className="text-(length:--gc-text-xs) break-all text-(--gc-muted)">
          {fill(t.jobId, { id: jobId })}
          {job && (
            <span data-testid="job-state" data-state={job.state}>
              {' · '}
              {t[`state_${job.state}`]}
            </span>
          )}
        </p>
      </header>

      {problem && <ErrorPanel problem={problem} onReconnect={onReconnect} />}

      {!job && !problem && (
        <p className="flex items-center gap-(--gc-space-2) text-(--gc-muted)" data-testid="connecting">
          <LoaderCircle aria-hidden className="size-5 animate-spin" />
          {t.connecting}
        </p>
      )}

      {job?.state === 'failed' && <FailedPanel job={job} />}

      {job?.state === 'done' && sessionId && (
        <div role="status" className="flex flex-col gap-(--gc-space-1)" data-testid="job-done">
          <p className="font-semibold text-(--gc-status-ok)">{t.doneTitle}</p>
          <p className="text-(length:--gc-text-sm)">
            {t.opening}{' '}
            <Link to={toPath(PATHS.report, { sessionId })} className="font-semibold text-(--gc-accent) underline">
              {t.openReport}
            </Link>
          </p>
        </div>
      )}

      {job && <ProgressLog stages={job.stages} totalMs={job.total_ms} paused={problem !== null} />}
    </section>
  )
}

function Panel({ testId, icon, title, children }: { testId: string; icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <div
      role="alert"
      data-testid={testId}
      className="flex flex-col gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-4) text-(length:--gc-text-sm)"
    >
      <p className="flex items-center gap-(--gc-space-2) font-semibold">
        {icon}
        {title}
      </p>
      {children}
    </div>
  )
}

const BUTTON =
  'min-h-(--gc-tap) self-start rounded-(--gc-radius) bg-(--gc-accent) px-(--gc-space-4) font-semibold text-(--gc-accent-fg)'

function ErrorPanel({ problem, onReconnect }: { problem: JobError; onReconnect: () => void }) {
  const t = useStrings(strings)
  if (problem.kind === 'unreachable')
    return (
      <Panel testId="job-error" icon={<WifiOff aria-hidden className="size-5 shrink-0" />} title={t.unreachableTitle}>
        <p>{t.unreachableHint}</p>
        <button type="button" onClick={onReconnect} className={BUTTON}>
          {t.reconnect}
        </button>
      </Panel>
    )
  const title = problem.kind === 'not_found' ? t.notFound : problem.kind === 'contract' ? t.badData : t.otherError
  return (
    <Panel testId="job-error" icon={<CircleAlert aria-hidden className="size-5 shrink-0" />} title={title}>
      {problem.detail && <p className="text-(length:--gc-text-xs) break-all text-(--gc-muted)">{problem.detail}</p>}
      {problem.kind === 'not_found' ? (
        <Link to={toPath(PATHS.upload)} className="font-semibold text-(--gc-accent) underline">
          {t.uploadAnother}
        </Link>
      ) : (
        <button type="button" onClick={onReconnect} className={BUTTON}>
          {t.reconnect}
        </button>
      )}
    </Panel>
  )
}

/**
 * 重試：回上傳頁那個動作（影片還在瀏覽器裡的話），帶 autoStart：已經同意送雲端就直接再送一次。
 * 不知道動作（影片不在了）就回選動作。
 */
function retryUpload(navigate: ReturnType<typeof useNavigate>) {
  const exercise = getPendingClip()?.exercise ?? undefined
  navigate(toPath(PATHS.upload, { exerciseId: exercise }), { state: { autoStart: exercise !== undefined } })
}

function FailedPanel({ job }: { job: Job }) {
  const t = useStrings(strings)
  const tp = useStrings(progressStrings)
  const lang = useLang()
  const navigate = useNavigate()
  const stage = job.stages.find((s) => s.state === 'failed') ?? null
  const error = job.error ?? stage?.error ?? null
  return (
    <Panel testId="job-failed" icon={<CircleAlert aria-hidden className="size-5 shrink-0" />} title={t.failedTitle}>
      {stage && <p data-testid="failed-step">{fill(t.failedAt, { step: stageName(stage, lang) })}</p>}
      {error && <p data-testid="failed-reason">{fill(t.reason, { reason: errorLabel(error, tp) })}</p>}
      <button type="button" onClick={() => retryUpload(navigate)} className={BUTTON}>
        {t.retry}
      </button>
      <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.retryHint}</p>
    </Panel>
  )
}
