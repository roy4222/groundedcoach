import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Pause, Play } from 'lucide-react'
import { currentSource } from '@/lib/api/source'
import { useLang, useStrings } from '@/lib/i18n'
import { formatSec } from './format'
import { containRect, frameAt } from './frames'
import { layers } from './layers'
import { RATES, usePlayhead, type PlayheadStore } from './playhead'
import strings from './strings'
import type { AnalysisData, DataWarning } from './useAnalysisData'

export type VideoSource = { kind: 'clip' | 'url'; src: string } | { kind: 'none'; failed?: boolean }

const btn =
  'inline-flex size-9 shrink-0 items-center justify-center rounded-full border border-(--gc-border) bg-(--gc-surface) disabled:opacity-40'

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
  const p = usePlayhead()
  const { session, series } = data
  const boxRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [videoEl, setVideoEl] = useState<HTMLVideoElement | null>(null)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const kf0 = session.keyframes[0]
  const [media, setMedia] = useState({ w: kf0?.w ?? 3, h: kf0?.h ?? 4 })
  const [enabled, setEnabled] = useState(() => new Set(layers.filter((l) => l.defaultOn).map((l) => l.id)))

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
  const frame = useMemo(() => (series ? frameAt(series, p.t) : null), [series, p.t])
  const env = useMemo(() => ({ data, t: p.t, lang }), [data, p.t, lang])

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
    const drawn: Record<string, unknown> = {}
    if (frame)
      for (const layer of layers) {
        if (!enabled.has(layer.id)) continue
        ctx.save()
        drawn[layer.id] = layer.draw(ctx, frame, vp, env) ?? {}
        ctx.restore()
      }
    canvas.dataset.vp = [vp.x, vp.y, vp.w, vp.h].join(',')
    canvas.dataset.dpr = String(dpr)
    canvas.dataset.drawn = JSON.stringify(drawn)
  }, [frame, env, enabled, vp, box])

  const seriesError = data.warnings.find((w): w is Extract<DataWarning, { kind: 'series' }> => w.kind === 'series')
  const reps = session.reps
  const i = reps.findIndex((r) => r.rep === p.rep)
  const currentKeyframes = session.keyframes.filter((k) => k.rep === p.rep)
  const kfUrl = (id: string) =>
    `${currentSource().base()}/api/sessions/${encodeURIComponent(sessionId)}/keyframes/${encodeURIComponent(id)}`

  return (
    <div
      data-testid="video-stage"
      data-t={p.t.toFixed(3)}
      data-duration={p.duration}
      data-playing={p.playing}
      data-source={video.kind}
      className="flex flex-col gap-(--gc-space-1) bg-(--gc-bg) pb-(--gc-space-1)"
    >
      <div
        ref={boxRef}
        className="relative h-[calc(45dvh-5.75rem)] min-h-40 overflow-hidden rounded-(--gc-radius) bg-neutral-900 min-[900px]:landscape:h-[calc(100dvh-13rem)]"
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
        {/* 影片上方的說明：沒有影片的提示＋打開的圖層各自的說明（出處、這一幀為什麼沒畫） */}
        <div className="pointer-events-none absolute inset-x-0 top-0 flex flex-col text-(length:--gc-text-xs) text-white">
          {video.kind === 'none' && (
            <p role="status" data-testid="no-video" className="bg-black/60 px-(--gc-space-3) py-(--gc-space-1)">
              {video.failed ? t.videoFailed : t.noVideo}
            </p>
          )}
          {layers.map(
            ({ id, Caption }) =>
              Caption &&
              enabled.has(id) && (
                <div key={id} data-layer-caption={id} className="pointer-events-auto bg-black/60 px-(--gc-space-3) py-(--gc-space-1)">
                  <Caption env={env} frame={frame} viewport={vp} />
                </div>
              ),
          )}
        </div>
        {video.kind === 'none' && currentKeyframes.length > 0 && (
          <ul
            data-testid="keyframes"
            aria-label={t.keyframes}
            className="absolute right-(--gc-space-2) bottom-(--gc-space-2) flex gap-(--gc-space-1)"
          >
            {currentKeyframes.map((k) => (
              <li key={k.id}>
                <button type="button" onClick={() => store.seek(k.t_sec)} title={t[`keyframe_${k.role}`]}>
                  <img
                    src={kfUrl(k.id)}
                    alt={`${t.keyframes}: ${t[`keyframe_${k.role}`]}`}
                    width={k.w}
                    height={k.h}
                    className="h-14 w-auto rounded border border-white/70 bg-neutral-700 object-cover"
                  />
                </button>
              </li>
            ))}
          </ul>
        )}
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

      <div className="flex items-center gap-(--gc-space-2)">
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

      {/* 速度＋圖層開關排一行，圖層多了就橫向捲（不換行，手機上影片區才不會變高） */}
      <div className="flex items-center gap-x-(--gc-space-3) overflow-x-auto whitespace-nowrap text-(length:--gc-text-xs)">
        <div role="group" aria-label={t.speed} className="flex shrink-0 items-center gap-(--gc-space-1)">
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
        <fieldset className="flex shrink-0 items-center gap-(--gc-space-3)">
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
