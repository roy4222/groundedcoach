import { useCallback, useEffect, useRef, useState, type ComponentType } from 'react'
import { Link, useSearchParams } from 'react-router'
import { PATHS, toPath } from '@/app/paths'
import { useSetting } from '@/app/user'
import { useStrings } from '@/lib/i18n'
import { cues } from './cues'
import strings from './live.strings'
import { useLiveSettings } from './liveSettings'
import { overlays } from './overlays'
import { pickTransport, transports, type TransportStats } from './transports'
import { useLiveSession, type LiveSnapshot } from './useLiveSession'

/**
 * 相機：不收音（即時只送影像）；預設前鏡頭，人面對螢幕才看得到次數和提示（錄影維持後鏡頭）。
 * PM 12/11 定（ROY-632）：useCamera 若本來就能切鏡頭，即時模式保留切換；不另加切換功能。
 * D8a6 的 `useCamera` 合併後改用它（ROY-628），這裡只留條件；它預設後鏡頭，要傳前鏡頭。
 */
const LIVE_CAMERA = {
  audio: false,
  video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 } },
} as const satisfies MediaStreamConstraints

/** 沒帶 `?exercise=` 時用的動作（D8a3 的選動作頁會帶）。 */
const DEFAULT_EXERCISE = 'bicep_curl'

// D8a3 的 3D 預留位：有這個檔就放在右上角，沒有就不放（不直接 import 還不存在的檔）。
type PreviewSlotProps = { exerciseId: string; mode: 'demo' | 'error'; size?: number }
type PreviewSlotModule = { PreviewSlot?: ComponentType<PreviewSlotProps>; default?: ComponentType<PreviewSlotProps> }
const slotModule = Object.values(import.meta.glob<PreviewSlotModule>('@/components/PreviewSlot.tsx', { eager: true }))[0]
const PreviewSlot = slotModule?.PreviewSlot ?? slotModule?.default ?? null

const RUNNING: LiveSnapshot['state'][] = ['connecting', 'live', 'reconnecting']

export default function LivePage() {
  const t = useStrings(strings)
  const [params] = useSearchParams()
  const exercise = params.get('exercise') || DEFAULT_EXERCISE
  const mode = useSetting('mode')
  const settings = useLiveSettings()
  const def = pickTransport(transports, settings.transport, mode)
  const { snapshot, feed, start, stop, stats } = useLiveSession()
  const running = RUNNING.includes(snapshot.state)

  const videoRef = useRef<HTMLVideoElement>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const [cameraError, setCameraError] = useState<'cameraDenied' | 'cameraFailed' | null>(null)
  const [, setStatsTick] = useState(0)

  const releaseCamera = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop())
    streamRef.current = null
  }, [])

  const openCamera = useCallback(async () => {
    const stream = await navigator.mediaDevices.getUserMedia(LIVE_CAMERA)
    releaseCamera()
    streamRef.current = stream
    if (videoRef.current) videoRef.current.srcObject = stream
    return stream
  }, [releaseCamera])

  const onStart = async () => {
    if (!def) return
    setCameraError(null)
    let stream: MediaStream
    try {
      stream = await openCamera()
    } catch (error) {
      setCameraError(error instanceof DOMException && error.name === 'NotAllowedError' ? 'cameraDenied' : 'cameraFailed')
      return
    }
    const opts = { exercise, fps: settings.fps, longEdge: settings.longEdge, params: new URLSearchParams(params) }
    start(stream, () => def.create(opts), openCamera)
  }

  // 一組結束就關相機；離開頁面也關。
  useEffect(() => {
    if (snapshot.state === 'ended') releaseCamera()
  }, [snapshot.state, releaseCamera])
  useEffect(() => releaseCamera, [releaseCamera])

  // 連線數字：進行中每半秒重畫一次；結束時 stats() 留最後一次的數字。
  useEffect(() => {
    if (!running) return
    const id = setInterval(() => setStatsTick((n) => n + 1), 500)
    return () => clearInterval(id)
  }, [running])
  const transportStats = stats()

  const stateText = snapshot.state === 'ended' ? t[`end_${snapshot.endReason ?? 'stopped'}`] : t[`state_${snapshot.state}`]
  const pluginProps = { feed, snapshot, exercise }

  return (
    <section data-testid="live-page" className="flex flex-col gap-(--gc-space-3)">
      <div className="flex items-baseline justify-between gap-(--gc-space-2)">
        <h1 className="text-(length:--gc-text-xl) font-bold">{t.title}</h1>
        <span className="flex items-baseline gap-(--gc-space-2)">
          {/* 目前實際送影像的傳輸（自動會從 WebRTC 退回 WebSocket） */}
          {transportStats?.transport && (
            <span
              data-testid="live-transport"
              data-transport={transportStats.transport}
              className="rounded-(--gc-radius) border border-(--gc-border) px-(--gc-space-1) text-(length:--gc-text-xs) text-(--gc-muted)"
            >
              {viaName(t, transportStats.transport)}
            </span>
          )}
          <span
            data-testid="live-state"
            data-state={snapshot.state}
            role="status"
            className="text-(length:--gc-text-sm) font-semibold text-(--gc-muted)"
          >
            {stateText}
          </span>
        </span>
      </div>
      {snapshot.state === 'idle' && <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.intro}</p>}

      <div data-testid="live-stage" className="relative h-[62dvh] overflow-hidden rounded-(--gc-radius) bg-(--gc-fg)">
        <video
          ref={videoRef}
          data-testid="live-video"
          autoPlay
          muted
          playsInline
          className="absolute inset-0 size-full object-cover"
        />
        {overlays.map(({ id, Component }) => (
          <Component key={id} {...pluginProps} />
        ))}
        {cues.map(({ id, Component }) => (
          <Component key={id} {...pluginProps} />
        ))}
        {PreviewSlot && (
          <div className="absolute right-(--gc-space-2) top-(--gc-space-2)">
            <PreviewSlot exerciseId={exercise} mode="demo" size={96} />
          </div>
        )}
      </div>

      {cameraError && (
        <p role="alert" className="text-(length:--gc-text-sm)">
          {t[cameraError]}{' '}
          <Link to={PATHS.upload} className="font-semibold text-(--gc-accent) underline">
            {t.uploadInstead}
          </Link>
        </p>
      )}
      {!def && <p role="alert">{t.noTransport}</p>}
      {snapshot.state === 'ended' && snapshot.endReason === 'set_end' && snapshot.sessionId && (
        <Link
          to={toPath(PATHS.report, { sessionId: snapshot.sessionId })}
          className="font-semibold text-(--gc-accent) underline"
        >
          {t.viewReport}
        </Link>
      )}

      <button
        type="button"
        disabled={!def}
        onClick={running ? stop : onStart}
        className="min-h-(--gc-tap) rounded-(--gc-radius) bg-(--gc-accent) px-(--gc-space-4) text-(length:--gc-text-lg) font-semibold text-(--gc-accent-fg) disabled:opacity-50"
      >
        {running ? t.stop : snapshot.state === 'ended' ? t.again : t.start}
      </button>
      <p className="text-(length:--gc-text-xs) text-(--gc-muted)">{t.noAudio}</p>
      <StatsPanel stats={transportStats} snapshot={snapshot} />
    </section>
  )
}

/** 傳輸 id → 短名稱（WebRTC／WebSocket）；不認得的照 id 顯示。 */
function viaName(t: { via_webrtc: string; via_ws_jpeg: string }, id: string): string {
  return id === 'webrtc' ? t.via_webrtc : id === 'ws_jpeg' ? t.via_ws_jpeg : id
}

/** 連線數字：實際送出的每秒張數、丟幀數等（驗收看這裡）。 */
function StatsPanel({ stats, snapshot }: { stats: TransportStats | null; snapshot: LiveSnapshot }) {
  const t = useStrings(strings)
  if (!stats) return null
  const rows: [string, string, string][] = [
    ['transport', t.stat_transport, stats.transport ? viaName(t, stats.transport) : '–'],
    ['path', t.stat_path, stats.path ? t[`path_${stats.path}`] : '–'],
    ['fps', t.stat_fps, stats.fps.toFixed(1)],
    ['sent', t.stat_sent, String(stats.framesSent)],
    ['dropped', t.stat_dropped, String(stats.framesDropped)],
    ['size', t.stat_size, stats.frameSize ? `${stats.frameSize.width}×${stats.frameSize.height}` : '–'],
    ['reconnects', t.stat_reconnects, String(stats.reconnects)],
    ['server', t.stat_server, snapshot.serverStats ? String(snapshot.serverStats.framesReceived) : '–'],
    ['cues-dropped', t.stat_cuesDropped, String(snapshot.cuesDropped)],
  ]
  return (
    <details className="text-(length:--gc-text-xs) text-(--gc-muted)">
      <summary className="cursor-pointer">{t.statsTitle}</summary>
      <dl data-testid="live-stats" className="mt-(--gc-space-2) grid grid-cols-2 gap-x-(--gc-space-3) gap-y-(--gc-space-1)">
        {rows.map(([key, label, value]) => (
          <div key={key} className="contents">
            <dt>{label}</dt>
            <dd data-testid={`stat-${key}`} className="font-mono tabular-nums">
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </details>
  )
}
