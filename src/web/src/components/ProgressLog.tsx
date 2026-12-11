import { ChevronDown, CircleCheck, CircleDashed, CircleMinus, CircleX, LoaderCircle, TimerOff } from 'lucide-react'
import { useId, useState } from 'react'
import type { z } from 'zod'
import type { ErrorBody } from '@contracts/common'
import type { Stage as StageSchema } from '@contracts/job'
import { useLang, useStrings, type Lang } from '@/lib/i18n'
import strings from './ProgressLog.strings'

export type Stage = z.output<typeof StageSchema>
type T = Record<keyof (typeof strings)['en'], string>
export type ProgressLogStrings = T

/**
 * 進度 log：步驟清單完全照 job 回應的 `stages[]` 畫（不寫死步驟名、不用計時器假裝進度）。
 * 每列：狀態圖示＋步驟名＋狀態文字＋（有的話）第幾個／共幾個＋毫秒；點開看這一步的每次 MCP 呼叫。
 * props：stages、totalMs（job 回應原樣傳進來）、expandable（預設 true）、paused（預設 false）。
 * D8b2 的耗時面板重用這個元件。
 */
export function ProgressLog({
  stages,
  totalMs,
  expandable = true,
  paused = false,
}: {
  stages: Stage[]
  totalMs: number | null
  /** 有 MCP 呼叫的步驟可以點開 */
  expandable?: boolean
  /** true＝資料停在某一刻（例：連不上），進行中的圖示不轉 */
  paused?: boolean
}) {
  const t = useStrings(strings)
  const lang = useLang()
  return (
    <div className="flex flex-col gap-(--gc-space-3)">
      <ol aria-label={t.listLabel} data-testid="progress-log" className="flex flex-col divide-y divide-(--gc-border) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface)">
        {stages.map((stage) => (
          <StageRow key={stage.id} stage={stage} t={t} lang={lang} expandable={expandable} paused={paused} />
        ))}
      </ol>
      <p className="flex justify-between px-(--gc-space-3) text-(length:--gc-text-sm) font-semibold" data-testid="total-ms">
        <span>{t.total}</span>
        <span className="tabular-nums">{formatMs(totalMs, t.tbd)}</span>
      </p>
    </div>
  )
}

function StageRow({ stage, t, lang, expandable, paused }: { stage: Stage; t: T; lang: Lang; expandable: boolean; paused: boolean }) {
  const [open, setOpen] = useState(false)
  const callsId = useId()
  const name = stageName(stage, lang)
  const key = stateKey(stage)
  const calls = stage.tool_calls
  const canOpen = expandable && calls.length > 0
  return (
    <li data-stage={stage.id} data-state={stage.state} className="flex flex-col gap-(--gc-space-2) p-(--gc-space-3)">
      <div className="flex items-center gap-(--gc-space-2)">
        <StateIcon stage={stage} paused={paused} />
        <span className="min-w-0 flex-1 font-medium break-words" data-testid="stage-name">
          {name}
        </span>
        <span className={`text-(length:--gc-text-xs) ${STATE_TEXT[key]}`} data-testid="stage-state">
          {t[`state_${key}`]}
        </span>
        <span className="w-20 shrink-0 text-right text-(length:--gc-text-sm) tabular-nums" data-testid="stage-ms">
          {formatMs(stage.ms, t.tbd)}
        </span>
      </div>
      {stage.progress && (
        <div className="flex items-center gap-(--gc-space-2) pl-(--gc-space-6)" data-testid="stage-progress">
          <progress
            max={stage.progress.total}
            value={stage.progress.current}
            aria-label={fill(t.progressLabel, { step: name, ...stage.progress })}
            className="h-1.5 flex-1 accent-(--gc-accent)"
          />
          <span className="text-(length:--gc-text-sm) tabular-nums">{fill(t.progress, stage.progress)}</span>
        </div>
      )}
      {stage.error && (
        <p className="pl-(--gc-space-6) text-(length:--gc-text-sm) text-(--gc-status-fix)" data-testid="stage-error">
          {errorLabel(stage.error, t)}
        </p>
      )}
      {canOpen && (
        <div className="pl-(--gc-space-6)">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={callsId}
            onClick={() => setOpen((o) => !o)}
            className="flex min-h-(--gc-tap) items-center gap-(--gc-space-1) text-(length:--gc-text-sm) text-(--gc-accent)"
          >
            <ChevronDown aria-hidden className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`} />
            {calls.length === 1 ? t.callsOne : fill(t.calls, { n: calls.length })}
          </button>
          {open && (
            <ul id={callsId} data-testid="tool-calls" className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)">
              {calls.map((call, i) => (
                <li key={i} data-call={call.name} className="flex items-baseline gap-(--gc-space-2)">
                  <span className="text-(length:--gc-text-xs) text-(--gc-muted)">{t[`kind_${call.kind}`]}</span>
                  <code className="min-w-0 flex-1 break-all" data-testid="call-name">
                    {call.name}
                  </code>
                  {!call.ok && <span className="text-(--gc-status-fix)">{t.callFailed}</span>}
                  {call.stub && <span className="text-(--gc-muted)">{t.callStub}</span>}
                  <span className="tabular-nums" data-testid="call-ms">
                    {formatMs(call.ms, t.tbd)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  )
}

type StateKey = Stage['state'] | 'timeout'

const STATE_TEXT: Record<StateKey, string> = {
  pending: 'text-(--gc-muted)',
  running: 'text-(--gc-accent)',
  done: 'text-(--gc-status-ok)',
  failed: 'text-(--gc-status-fix)',
  timeout: 'text-(--gc-status-fix)',
  skipped: 'text-(--gc-muted)',
}

function StateIcon({ stage, paused }: { stage: Stage; paused: boolean }) {
  const cls = 'size-5 shrink-0'
  switch (stateKey(stage)) {
    case 'done':
      return <CircleCheck aria-hidden data-done-marker className={`${cls} text-(--gc-status-ok)`} />
    case 'running':
      return <LoaderCircle aria-hidden data-spinner={!paused} className={`${cls} text-(--gc-accent) ${paused ? '' : 'animate-spin'}`} />
    case 'failed':
      return <CircleX aria-hidden className={`${cls} text-(--gc-status-fix)`} />
    case 'timeout':
      return <TimerOff aria-hidden className={`${cls} text-(--gc-status-fix)`} />
    case 'skipped':
      return <CircleMinus aria-hidden className={`${cls} text-(--gc-muted)`} />
    case 'pending':
      return <CircleDashed aria-hidden className={`${cls} text-(--gc-muted)`} />
  }
}

/** 毫秒：沒量到（null）顯示 TBD，不顯示 0。 */
export function formatMs(ms: number | null, tbd = 'TBD'): string {
  return ms === null ? tbd : `${Math.round(ms)} ms`
}

/** 步驟名：中文介面用 name.zh，沒有就顯示英文名。 */
export function stageName(stage: Pick<Stage, 'name'>, lang: Lang): string {
  return (lang === 'zh' ? stage.name.zh : undefined) ?? stage.name.en
}

/** 狀態：逾時由後端轉成 failed＋error.code＝timeout，畫面顯示「逾時」。 */
export function stateKey(stage: Pick<Stage, 'state' | 'error'>): StateKey {
  return stage.state === 'failed' && stage.error?.code === 'timeout' ? 'timeout' : stage.state
}

type ErrorBodyT = z.output<typeof ErrorBody>
const KNOWN_ERRORS = ['timeout', 'interrupted', 'decode_failed', 'unsupported_codec', 'video_too_long', 'internal'] as const

/** 錯誤原因：認得的代碼顯示白話（例：逾時），後面附後端的原文。 */
export function errorLabel(error: ErrorBodyT, t: T): string {
  const known = (KNOWN_ERRORS as readonly string[]).includes(error.code)
    ? t[`error_${error.code as (typeof KNOWN_ERRORS)[number]}`]
    : error.code
  return error.message ? `${known} — ${error.message}` : known
}

function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (m, key: string) => (key in vars ? String(vars[key]) : m))
}
