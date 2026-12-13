import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { ChevronLeft, ChevronRight, Pause, Play } from 'lucide-react'
import { useLang, useStrings } from '@/lib/i18n'
import { formatSec } from './format'
import { containRect, frameAt } from './frames'
import { createKeyframeLoader, type KeyframeLoader } from './keyframes'
import { layers } from './layers'
import { RATES, usePlayhead, type PlayheadStore } from './playhead'
import strings from './strings'
import type { AnalysisData, DataWarning } from './useAnalysisData'

export type VideoSource = { kind: 'clip' | 'url'; src: string } | { kind: 'none'; failed?: boolean }

const btn =
  'inline-flex size-9 shrink-0 items-center justify-center rounded-full border border-(--gc-border) bg-(--gc-surface) disabled:opacity-40'

/** 3D 小人（three.js）晚一點載，不拖慢影片與面板。 */
const Figure = lazy(() => import('@/components/figure/Figure').then((m) => ({ default: m.Figure })))

/** 寬螢幕（≥ 1024，和外殼的 lg 一樣）：小人放大。 */
const WIDE = '(min-width: 1024px)'
const subscribeWide = (cb: () => void) => {
  const mq = window.matchMedia(WIDE)
  mq.addEventListener('change', cb)
  return () => mq.removeEventListener('change', cb)
}
const useWide = () => useSyncExternalStore(subscribeWide, () => window.matchMedia(WIDE).matches)

type Keyframe = AnalysisData['session']['keyframes'][number]

/**
 * 一張關鍵幀的縮圖。圖由 loader 取（真後端帶示範碼取、轉成 object URL；見 keyframes.ts），
 * 取到之前（或取不到）是灰底的框，data-state 是 loading｜ready｜error。
 */
function KeyframeThumb({ loader, k, alt }: { loader: KeyframeLoader; k: Keyframe; alt: string }) {
  const [got, setGot] = useState<{ id: string; src: string | null }>({ id: '', src: null })
  useEffect(() => {
    let alive = true
    loader.load(k.id).then(
      (src) => alive && setGot({ id: k.id, src }),
      () => alive && setGot({ id: k.id, src: null }),
    )
    return () => {
      alive = false
    }
  }, [loader, k.id])
  const mine = got.id === k.id
  return (
    <img
      src={mine && got.src ? got.src : undefined}
      data-state={!mine ? 'loading' : got.src ? 'ready' : 'error'}
      alt={alt}
      width={k.w}
      height={k.h}
      className="h-14 w-auto rounded border border-white/70 bg-neutral-700 object-cover"
    />
  )
}

/** 左（手機是上）：影片＋疊在上面的畫布＋控制列。沒有影片時用內部時鐘播骨架，旁邊放這一下的關鍵幀。 */
export function VideoStage({
  data,
  sessionId,
  store,
  video,
  onVideoError,
}: {
  data: AnalysisData
  sessionId: string
  store: PlayheadStore
  video: VideoSource
  onVideoError: () => void
}) {
  const t = useStrings(strings)
  const lang = useLang()
  const wide = useWide()
  const p = usePlayhead()
  const { session, series } = data
  const boxRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [videoEl, setVideoEl] = useState<HTMLVideoElement | null>(null)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const kf0 = session.keyframes[0]
  const [media, setMedia] = useState({ w: kf0?.w ?? 3, h: kf0?.h ?? 4 })
  const [enabled, setEnabled] = useState(() => new Set(layers.filter((l) => l.defaultOn).map((l) => l.id)))
  // 關鍵幀的圖：一場一個 loader，離開畫面時收掉取圖用的 object URL（dispose 之後再要照樣取得到，StrictMode 重跑也沒事）
  const keyframeLoader = useMemo(() => createKeyframeLoader(sessionId), [sessionId])
  useEffect(() => () => keyframeLoader.dispose(), [keyframeLoader])

  useEffect(() => {
    store.attachVideo(videoEl)
    return () => store.attachVideo(null)
  }, [store, videoEl])

  useLayoutEffect(() => {
    const el = boxRef.current
    if (!el) return
    const measure = () => setBox({ w: el.clientWidth, h: el.clientHeight })
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const vp = useMemo(() => (box.w && box.h ? containRect(box.w, box.h, media.w, media.h) : null), [box, media])

  // 每次時間、開關、大小變了就重畫一次（時間來自影片的那一幀）
  useLayoutEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || !vp) return
    const dpr = window.devicePixelRatio || 1
    const w = Math.round(box.w * dpr)
    const h = Math.round(box.h * dpr)
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w
      canvas.height = h
    }
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, w, h)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    const frame = series ? frameAt(series, p.t) : null
    const drawn: Record<string, unknown> = {}
    if (frame)
      for (const layer of layers) {
        if (!enabled.has(layer.id)) continue
        ctx.save()
        drawn[layer.id] = layer.draw(ctx, frame, vp) ?? {}
        ctx.restore()
      }
    canvas.dataset.vp = [vp.x, vp.y, vp.w, vp.h].join(',')
    canvas.dataset.dpr = String(dpr)
    canvas.dataset.drawn = JSON.stringify(drawn)
  }, [p.t, enabled, vp, box, series])

  const seriesError = data.warnings.find((w): w is Extract<DataWarning, { kind: 'series' }> => w.kind === 'series')
  const reps = session.reps
  const i = reps.findIndex((r) => r.rep === p.rep)
  const currentKeyframes = session.keyframes.filter((k) => k.rep === p.rep)

  return (
    <div
      data-testid="video-stage"
      data-t={p.t.toFixed(3)}
      data-duration={p.duration}
      data-playing={p.playing}
      data-source={video.kind}
      className="flex flex-col bg-(--gc-stage) lg:h-full"
    >
      <div
        ref={boxRef}
        // 手機：16:9 的舞台；寬螢幕：填滿左欄，扣掉下面的控制列
        className="relative aspect-video w-full overflow-hidden bg-(--gc-stage) lg:aspect-auto lg:min-h-0 lg:flex-1"
      >
        {video.kind !== 'none' && (
          <video
            ref={setVideoEl}
            data-testid="video"
            src={video.src}
            playsInline
            muted
            preload="auto"
            className="absolute inset-0 size-full object-contain"
            onLoadedMetadata={(e) => {
              const v = e.currentTarget
              if (v.videoWidth && v.videoHeight) setMedia({ w: v.videoWidth, h: v.videoHeight })
            }}
            onError={onVideoError}
          />
        )}
        <canvas ref={canvasRef} data-testid="overlay" className="pointer-events-none absolute inset-0 size-full" />
        {video.kind === 'none' && (
          <p
            role="status"
            data-testid="no-video"
            className="absolute inset-x-0 top-0 bg-black/60 px-(--gc-space-3) py-(--gc-space-1) text-(length:--gc-text-xs) text-white"
          >
            {video.failed ? t.videoFailed : t.noVideo}
          </p>
        )}
        {video.kind === 'none' && currentKeyframes.length > 0 && (
          <ul
            data-testid="keyframes"
            aria-label={t.keyframes}
            className="absolute right-(--gc-space-2) bottom-(--gc-space-2) flex gap-(--gc-space-1)"
          >
            {currentKeyframes.map((k) => (
              <li key={k.id}>
                <button type="button" onClick={() => store.seek(k.t_sec)} title={t[`keyframe_${k.role}`]}>
                  <KeyframeThumb loader={keyframeLoader} k={k} alt={`${t.keyframes}: ${t[`keyframe_${k.role}`]}`} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <div data-testid="standard-figure" className="absolute top-2 right-2 flex flex-col items-end gap-1">
          <Suspense fallback={null}>
            <Figure exerciseId={session.exercise} size={wide ? 160 : 56} paused={p.playing} />
          </Suspense>
          <span className="rounded bg-black/60 px-2 py-0.5 text-[11px] text-white/80">{t.standard}</span>
        </div>
        {!series && (
          <p
            role="status"
            data-testid="no-series"
            className="absolute inset-x-0 bottom-0 bg-black/60 px-(--gc-space-3) py-(--gc-space-1) text-(length:--gc-text-xs) break-words text-white"
          >
            {seriesError ? t.seriesFailed : t.noSeries}
            {seriesError && <span className="block opacity-80">{seriesError.message}</span>}
          </p>
        )}
      </div>

      <div className="flex items-center gap-(--gc-space-2) px-(--gc-space-3) pt-(--gc-space-2)">
        <button type="button" className={btn} aria-label={p.playing ? t.pause : t.play} onClick={p.playing ? p.pause : p.play}>
          {p.playing ? <Pause aria-hidden className="size-4" /> : <Play aria-hidden className="size-4" />}
        </button>
        <button type="button" className={btn} aria-label={t.prevRep} disabled={i <= 0} onClick={() => p.selectRep(reps[i - 1]!.rep)}>
          <ChevronLeft aria-hidden className="size-4" />
        </button>
        <button
          type="button"
          className={btn}
          aria-label={t.nextRep}
          disabled={i < 0 || i >= reps.length - 1}
          onClick={() => p.selectRep(reps[i + 1]!.rep)}
        >
          <ChevronRight aria-hidden className="size-4" />
        </button>
        <input
          type="range"
          aria-label={t.seek}
          min={0}
          max={p.duration}
          step="any"
          value={p.t}
          onChange={(e) => p.seek(Number(e.currentTarget.value))}
          className="min-w-0 flex-1 accent-(--gc-accent)"
        />
        <span className="shrink-0 text-(length:--gc-text-xs) tabular-nums text-(--gc-muted)">
          {formatSec(p.t)} / {formatSec(p.duration)}
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-x-(--gc-space-3) gap-y-(--gc-space-1) px-(--gc-space-3) pt-(--gc-space-1) pb-(--gc-space-2) text-(length:--gc-text-xs)">
        <div role="group" aria-label={t.speed} className="flex items-center gap-(--gc-space-1)">
          {RATES.map((r) => (
            <button
              key={r}
              type="button"
              aria-pressed={p.rate === r}
              onClick={() => p.setRate(r)}
              className={`h-7 rounded-full border px-(--gc-space-2) ${p.rate === r ? 'border-(--gc-accent) bg-(--gc-accent) text-(--gc-accent-fg)' : 'border-(--gc-border) bg-(--gc-surface)'}`}
            >
              {r}×
            </button>
          ))}
        </div>
        <fieldset className="flex items-center gap-(--gc-space-3)">
          <legend className="sr-only">{t.layers}</legend>
          {layers.map((l) => (
            <label key={l.id} className="inline-flex h-7 items-center gap-(--gc-space-1)">
              <input
                type="checkbox"
                checked={enabled.has(l.id)}
                onChange={(e) => {
                  const on = e.currentTarget.checked
                  setEnabled((prev) => {
                    const next = new Set(prev)
                    if (on) next.add(l.id)
                    else next.delete(l.id)
                    return next
                  })
                }}
              />
              {l.label[lang]}
            </label>
          ))}
        </fieldset>
      </div>
    </div>
  )
}
