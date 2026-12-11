import { type ComponentType, useEffect, useEffectEvent, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import type { z } from 'zod'
import type { Limits } from '@contracts/limits'
import { PATHS } from '@/app/paths'
import { api } from '@/lib/api/client'
import {
  canRecordInPage,
  extensionFor,
  pickMimeType,
  RECORD_CONSTRAINTS,
  VIDEO_BITS_PER_SECOND,
  type CameraErrorKind,
} from '@/lib/camera/camera'
import { useCamera } from '@/lib/camera/useCamera'
import { emit } from '@/lib/events'
import { useStrings } from '@/lib/i18n'
import { useWakeLock } from '@/lib/useWakeLock'
import { COUNTDOWN_SEC, startRecording, type Recording, type Take } from './recorder'
import strings from './strings'

/** /api/limits 讀不到時的上限（和 C1c 範例檔同值）。 */
const FALLBACK_MAX_SEC = 60

// 前置票的檔還沒合併時是空的：錄完照樣能預覽、能進上傳頁，只是不交棒；合併後自動接上（不寫死 import）。
type ClipStore = { setPendingClip?: (clip: File) => void }
const clipStore = Object.values(import.meta.glob<ClipStore>('/src/lib/clipStore.ts', { eager: true }))[0]
type SlotProps = { exerciseId: string; mode: 'demo' | 'error'; size: number }
type SlotModule = { PreviewSlot?: ComponentType<SlotProps>; default?: ComponentType<SlotProps> }
const slotModule = Object.values(import.meta.glob<SlotModule>('/src/components/PreviewSlot.tsx', { eager: true }))[0]
const PreviewSlot = slotModule?.PreviewSlot ?? slotModule?.default

type Phase =
  | { name: 'camera' }
  | { name: 'countdown'; left: number }
  | { name: 'recording'; startedAt: number }
  | { name: 'saving' }
  | { name: 'preview'; take: Take; url: string }
  | { name: 'failed'; unsupported: boolean }

const BUTTON =
  'inline-flex min-h-(--gc-tap) items-center justify-center rounded-(--gc-radius) px-(--gc-space-4) text-(length:--gc-text-base) font-semibold disabled:opacity-50'
const PRIMARY = `${BUTTON} bg-(--gc-accent) text-(--gc-accent-fg)`
const SECONDARY = `${BUTTON} border border-(--gc-border) bg-(--gc-surface)`

function clock(ms: number): string {
  const sec = Math.max(0, Math.floor(ms / 1000))
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`
}

export default function CapturePage() {
  const t = useStrings(strings)
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const exercise = params.get('exercise')
  const uploadHref = `${PATHS.upload}${exercise ? `?exercise=${encodeURIComponent(exercise)}` : ''}`
  const supported = canRecordInPage()
  /** 有動作、瀏覽器能錄，才開相機 */
  const active = supported && exercise !== null

  const camera = useCamera(RECORD_CONSTRAINTS)
  const { start: startCamera } = camera
  const [maxSec, setMaxSec] = useState<number | null>(null)
  const [phase, setPhase] = useState<Phase>({ name: 'camera' })
  const [now, setNow] = useState(() => Date.now())
  const recording = useRef<Recording | null>(null)
  const live = useRef<HTMLVideoElement>(null)
  // 架好手機、倒數、錄影時螢幕不熄；預覽與出錯時放開
  useWakeLock(active && camera.status !== 'error' && phase.name !== 'preview' && phase.name !== 'failed')

  // 開相機、讀長度上限
  useEffect(() => {
    if (!active) return
    void startCamera()
    const ctl = new AbortController()
    api
      .get<z.output<typeof Limits>>('/api/limits', { signal: ctl.signal })
      .then((limits) => setMaxSec(limits.max_duration_sec))
      .catch(() => {
        if (!ctl.signal.aborted) setMaxSec(FALLBACK_MAX_SEC)
      })
    return () => ctl.abort()
  }, [active, startCamera])

  useEffect(() => {
    if (live.current) live.current.srcObject = camera.stream
  }, [camera.stream, phase.name])

  // 離開頁面：丟掉錄到一半的、放掉預覽用的網址
  useEffect(() => () => recording.current?.cancel(), [])
  const previewUrl = phase.name === 'preview' ? phase.url : null
  useEffect(() => (previewUrl ? () => URL.revokeObjectURL(previewUrl) : undefined), [previewUrl])

  // 倒數 → 開錄
  const countdownLeft = phase.name === 'countdown' ? phase.left : null
  const onCountdownEnd = useEffectEvent(() => beginRecording())
  useEffect(() => {
    if (countdownLeft === null) return
    const timer = setTimeout(() => {
      if (countdownLeft > 1) setPhase({ name: 'countdown', left: countdownLeft - 1 })
      else onCountdownEnd()
    }, 1000)
    return () => clearTimeout(timer)
  }, [countdownLeft])

  // 錄影中的計時顯示
  const recordingSince = phase.name === 'recording' ? phase.startedAt : null
  useEffect(() => {
    if (recordingSince === null) return
    const timer = setInterval(() => setNow(Date.now()), 250)
    return () => clearInterval(timer)
  }, [recordingSince])

  function beginRecording() {
    const stream = camera.stream
    const mimeType = pickMimeType((type) => MediaRecorder.isTypeSupported(type))
    if (!mimeType) return setPhase({ name: 'failed', unsupported: true })
    if (!stream) return setPhase({ name: 'failed', unsupported: false })
    try {
      const recorder = new MediaRecorder(stream, { mimeType, videoBitsPerSecond: VIDEO_BITS_PER_SECOND })
      recording.current = startRecording(recorder, {
        maxMs: (maxSec ?? FALLBACK_MAX_SEC) * 1000,
        mimeType,
        onSetEnd: () => {
          setPhase({ name: 'saving' })
          // 頁面內錄影不數次數：reps 填 0（次數等分析結果）
          if (exercise) emit('set_end', { exercise, reps: 0 })
        },
        onDone: (take) => {
          recording.current = null
          setPhase({ name: 'preview', take, url: URL.createObjectURL(take.blob) })
        },
      })
      setNow(Date.now())
      setPhase({ name: 'recording', startedAt: recording.current.startedAt })
    } catch {
      setPhase({ name: 'failed', unsupported: false })
    }
  }

  function submit(take: Take) {
    // 檔案的類型只留主類型（video/webm;codecs=vp9 → video/webm），才對得上 /api/limits 的 accepted_types
    const type = take.mimeType.split(';')[0]!.trim()
    const file = new File([take.blob], `set-${Date.now()}.${extensionFor(type)}`, { type })
    clipStore?.setPendingClip?.(file)
    void navigate(uploadHref)
  }

  function retryCamera() {
    setPhase({ name: 'camera' })
    if (camera.status !== 'ready') void startCamera()
  }

  const uploadLink = (
    <Link to={uploadHref} className={SECONDARY} data-testid="use-upload">
      {t.useUpload}
    </Link>
  )
  const problem = (message: string, retry?: () => void) => (
    <div role="alert" className="flex flex-col gap-(--gc-space-3) rounded-(--gc-radius) border border-(--gc-status-fix) bg-(--gc-status-fix-bg) p-(--gc-space-4)">
      <p>{message}</p>
      <div className="flex flex-wrap gap-(--gc-space-2)">
        {uploadLink}
        {retry && (
          <button type="button" className={SECONDARY} onClick={retry}>
            {t.retry}
          </button>
        )}
      </div>
    </div>
  )

  let body
  if (!exercise)
    body = (
      <p className="flex flex-col items-start gap-(--gc-space-3)">
        {t.noExercise}
        <Link to={PATHS.home} className={SECONDARY}>
          {t.pickExercise}
        </Link>
      </p>
    )
  else if (!supported || (phase.name === 'failed' && phase.unsupported)) body = problem(t.err_unsupported)
  else if (phase.name === 'preview')
    body = (
      <section className="flex flex-col gap-(--gc-space-3)" aria-label={t.previewTitle}>
        <h2 className="text-(length:--gc-text-lg) font-semibold">{t.previewTitle}</h2>
        <video
          data-testid="take-preview"
          src={phase.url}
          controls
          playsInline
          muted
          className="max-h-[60dvh] w-full rounded-(--gc-radius) bg-black"
        />
        <div className="grid grid-cols-2 gap-(--gc-space-2)">
          <button type="button" className={SECONDARY} onClick={() => setPhase({ name: 'countdown', left: COUNTDOWN_SEC })}>
            {t.retake}
          </button>
          <button type="button" className={PRIMARY} onClick={() => submit(phase.take)}>
            {t.submit}
          </button>
        </div>
      </section>
    )
  else if (camera.status === 'error') {
    const kind: CameraErrorKind = camera.error ?? 'unknown'
    body = problem(t[`err_${kind}`], kind === 'unsupported' ? undefined : retryCamera)
  } else if (phase.name === 'failed') body = problem(t.err_record, retryCamera)
  else
    body = (
      <section className="flex flex-col gap-(--gc-space-3)">
        <div className="relative overflow-hidden rounded-(--gc-radius) bg-black">
          <video
            ref={live}
            data-testid="camera-live"
            autoPlay
            playsInline
            muted
            className="max-h-[60dvh] min-h-48 w-full object-contain"
          />
          <div
            data-testid="preview-slot"
            aria-label={t.demoSlot}
            className="absolute right-(--gc-space-2) top-(--gc-space-2) size-60 rounded-(--gc-radius) border border-dashed border-white/50"
          >
            {PreviewSlot && <PreviewSlot exerciseId={exercise} mode="demo" size={240} />}
          </div>
          {phase.name === 'countdown' && (
            <div
              data-testid="countdown"
              aria-live="assertive"
              className="absolute inset-0 flex items-center justify-center bg-black/40 text-[calc(var(--gc-text-2xl)*3)] font-bold text-white"
            >
              {phase.left}
            </div>
          )}
          {phase.name === 'recording' && (
            <div
              data-testid="recording"
              className="absolute left-(--gc-space-2) top-(--gc-space-2) flex items-center gap-(--gc-space-2) rounded-full bg-black/60 px-(--gc-space-3) py-(--gc-space-1) font-mono text-white"
            >
              <span aria-hidden className="size-3 rounded-full bg-(--gc-status-fix)" />
              <span className="sr-only">{t.recording}</span>
              {clock(now - phase.startedAt)} / {clock((maxSec ?? FALLBACK_MAX_SEC) * 1000)}
            </div>
          )}
        </div>
        {camera.status !== 'ready' && <p className="text-(--gc-muted)">{t.starting}</p>}
        {phase.name === 'camera' && (
          <button
            type="button"
            className={PRIMARY}
            disabled={camera.status !== 'ready' || maxSec === null}
            onClick={() => setPhase({ name: 'countdown', left: COUNTDOWN_SEC })}
          >
            {t.record}
          </button>
        )}
        {phase.name === 'countdown' && (
          <button type="button" className={SECONDARY} onClick={() => setPhase({ name: 'camera' })}>
            {t.cancel}
          </button>
        )}
        {phase.name === 'recording' && (
          <button type="button" className={`${BUTTON} bg-(--gc-status-fix) text-(--gc-accent-fg)`} onClick={() => recording.current?.stop()}>
            {t.stop}
          </button>
        )}
        {phase.name === 'saving' && (
          <p aria-live="polite" className="text-(--gc-muted)">
            {t.saving}
          </p>
        )}
        <div className="flex justify-end">{uploadLink}</div>
      </section>
    )

  return (
    <div className="flex flex-col gap-(--gc-space-4)">
      <header className="flex flex-col gap-(--gc-space-2)">
        <h1 className="text-(length:--gc-text-2xl) font-bold leading-tight">{t.title}</h1>
        <p className="text-(--gc-muted)">{t.intro}</p>
        {maxSec !== null && (
          <p data-testid="limit" data-sec={maxSec} className="text-(length:--gc-text-sm) text-(--gc-muted)">
            {t.limit.replace('{sec}', String(maxSec))}
          </p>
        )}
      </header>
      {body}
    </div>
  )
}
