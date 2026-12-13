import { CircleAlert, CircleCheck, CircleDashed, CircleX, LoaderCircle, TimerOff, WifiOff } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { errorLabel, stateKey, type Stage } from '@/components/ProgressLog'
import progressStrings from '@/components/ProgressLog.strings'
import type { Job } from '@/lib/api/useJob'
import { stageLabel } from '@/lib/coach/zh'
import { useLang, useStrings } from '@/lib/i18n'
import { fill, stageSec, visibleStages } from './checks'
import strings from './strings'

/** 進度區塊顯示哪一段：等影片、上傳中、分析中、好了、失敗（上傳或分析）。 */
export type Phase = 'idle' | 'uploading' | 'analyzing' | 'done' | 'failed'

/**
 * 同一頁的進度（取代整頁空白的「分析中」）：上傳進度條 → 每一步的狀態與秒數（跳過的步驟不列）→ 好了／失敗。
 * 步驟清單完全照 job 回應的 `stages[]` 畫；中文步驟名照步驟 id 對 lib/coach/zh.ts 的表（後端多半只給英文）。
 * children 放上傳失敗的原因（要用到上傳上限，由上傳頁給）。
 */
export function ProgressPanel(props: {
  phase: Phase
  /** 上傳進度 0～1（上傳中才有） */
  upload: number | null
  job: Job | null
  /** 輪詢出錯；retrying＝連不上，還在自動重試 */
  pollError: { retrying: boolean; detail: string } | null
  onRetry?: () => void
  children?: ReactNode
}) {
  const t = useStrings(strings)
  const { phase, job, pollError } = props
  const pct = Math.round((props.upload ?? 0) * 100)
  const failedStage = job?.stages.find((s) => s.state === 'failed') ?? null
  return (
    <section
      aria-labelledby="upload-progress-title"
      data-testid="upload-status"
      data-phase={phase}
      className="flex flex-col gap-(--gc-space-3) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-panel) p-(--gc-space-4)"
    >
      <h2 id="upload-progress-title" className="relative self-start pb-1 text-[15px] font-semibold tracking-wide">
        {t.progressTitle}
        <span aria-hidden className="absolute bottom-0 left-0 h-[3px] w-10 rounded bg-(--gc-accent)" />
      </h2>

      {phase === 'idle' && <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.idle}</p>}

      {props.upload !== null && (
        <div className="flex flex-col gap-(--gc-space-1)">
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

      {phase === 'analyzing' && !job && !pollError && (
        <p className="flex items-center gap-(--gc-space-2) text-(length:--gc-text-sm) text-(--gc-muted)">
          <LoaderCircle aria-hidden className="size-4 animate-spin" />
          {t.starting}
        </p>
      )}

      {job && <Steps stages={visibleStages(job.stages)} paused={pollError !== null} />}

      {pollError && (
        <p role="status" data-testid="poll-error" className="flex items-start gap-(--gc-space-2) text-(length:--gc-text-sm) text-(--gc-status-fix)">
          {pollError.retrying ? <WifiOff aria-hidden className="size-4 shrink-0" /> : <CircleAlert aria-hidden className="size-4 shrink-0" />}
          <span>
            {pollError.retrying ? t.pollRetrying : t.pollStopped}
            {!pollError.retrying && <span className="block text-(length:--gc-text-xs) break-all text-(--gc-muted)">{pollError.detail}</span>}
          </span>
        </p>
      )}

      {job?.state === 'done' && job.session_id && (
        <p role="status" data-testid="upload-done" className="text-(length:--gc-text-sm) font-semibold text-(--gc-status-ok)">
          {t.doneTitle}{' '}
          <Link to={toPath(PATHS.report, { sessionId: job.session_id })} className="text-(--gc-accent) underline">
            {t.openReport}
          </Link>
        </p>
      )}

      {job?.state === 'failed' && <AnalysisFailed job={job} stage={failedStage} onRetry={props.onRetry} />}

      {props.children}
    </section>
  )
}

const ICON = 'size-4 shrink-0'

function StepIcon({ stage, paused }: { stage: Stage; paused: boolean }) {
  switch (stateKey(stage)) {
    case 'done':
      return <CircleCheck aria-hidden className={`${ICON} text-(--gc-status-ok)`} />
    case 'running':
      return <LoaderCircle aria-hidden className={`${ICON} text-(--gc-accent) ${paused ? '' : 'animate-spin'}`} />
    case 'failed':
      return <CircleX aria-hidden className={`${ICON} text-(--gc-status-fix)`} />
    case 'timeout':
      return <TimerOff aria-hidden className={`${ICON} text-(--gc-status-fix)`} />
    default:
      return <CircleDashed aria-hidden className={`${ICON} text-(--gc-muted)`} />
  }
}

/** 每一步一列：圖示＋步驟名＋狀態（給螢幕報讀，畫面上看圖示）＋秒數或第幾個／共幾個。 */
function Steps({ stages, paused }: { stages: Stage[]; paused: boolean }) {
  const t = useStrings(strings)
  const tp = useStrings(progressStrings)
  const lang = useLang()
  return (
    <ol aria-label={t.stepsLabel} data-testid="upload-steps" className="flex flex-col gap-(--gc-space-2)">
      {stages.map((s) => {
        const sec = stageSec(s.ms)
        return (
          <li key={s.id} data-stage={s.id} data-state={s.state} className="flex items-center gap-(--gc-space-2) text-(length:--gc-text-sm)">
            <StepIcon stage={s} paused={paused} />
            <span className="min-w-0 flex-1 break-words">{stageLabel(s, lang)}</span>
            <span className="sr-only">{tp[`state_${stateKey(s)}`]}</span>
            <span data-testid="stage-sec" className="font-num text-(length:--gc-text-base) tabular-nums text-(--gc-muted)">
              {sec !== null ? fill(t.sec, { sec }) : s.progress ? fill(tp.progress, s.progress) : ''}
            </span>
          </li>
        )
      })}
    </ol>
  )
}

function AnalysisFailed({ job, stage, onRetry }: { job: Job; stage: Stage | null; onRetry?: () => void }) {
  const t = useStrings(strings)
  const tp = useStrings(progressStrings)
  const lang = useLang()
  const error = job.error ?? stage?.error ?? null
  return (
    <div role="alert" data-testid="analysis-failed" className={ALERT}>
      <p className="flex items-center gap-(--gc-space-2) font-semibold">
        <CircleAlert aria-hidden className="size-5 shrink-0" />
        {t.analysisFailed}
      </p>
      {stage && <p data-testid="failed-step">{fill(t.failedAt, { step: stageLabel(stage, lang) })}</p>}
      {error && <p data-testid="failed-reason">{fill(t.reason, { reason: errorLabel(error, tp) })}</p>}
      <p className="text-(--gc-muted)">{t.repick}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className={RETRY}>
          {t.retry}
        </button>
      )}
    </div>
  )
}

export const ALERT =
  'flex flex-col gap-(--gc-space-2) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-3) text-(length:--gc-text-sm) text-(--gc-fg)'
export const RETRY =
  'min-h-(--gc-tap) self-start rounded-(--gc-radius) border border-(--gc-accent) px-(--gc-space-4) font-semibold text-(--gc-accent)'
