import { useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router'
import { currentSource } from '@/lib/api/source'
import { useStrings } from '@/lib/i18n'
import { firstRepStart } from './frames'
import { panels } from './panels'
import { createPlayhead, PlayheadContext, usePlayhead, type PlayheadStore } from './playhead'
import strings from './strings'
import { useAnalysisData, type AnalysisData } from './useAnalysisData'
import { VideoStage, type VideoSource } from './VideoStage'

/** D8a5 的 lib/clipStore.ts（瀏覽器裡剛上傳或剛錄的影片）；那張合併前這裡是空的，直接跳下一順位。 */
const clipStore = Object.values(
  import.meta.glob<{ getClipForSession?: (sessionId: string) => unknown }>('/src/lib/clipStore.ts'),
)[0]

const fromUrl = (videoUrl: string | null): VideoSource => {
  if (!videoUrl) return { kind: 'none' }
  return { kind: 'url', src: videoUrl.startsWith('/api/') ? `${currentSource().base()}${videoUrl}` : videoUrl }
}

/** 影片來源依序：瀏覽器裡剛上傳的那份 → session 的 media.video_url → 都沒有（播骨架動畫）。影片不上傳第二次。 */
function useVideoSource(sessionId: string, videoUrl: string | null): [VideoSource | null, () => void] {
  const [source, setSource] = useState<VideoSource | null>(null)
  useEffect(() => {
    let alive = true
    let objectUrl: string | null = null
    void (async () => {
      let clip: unknown = null
      try {
        clip = clipStore ? await (await clipStore()).getClipForSession?.(sessionId) : null
      } catch {
        clip = null
      }
      if (!alive) return
      if (clip instanceof Blob) {
        objectUrl = URL.createObjectURL(clip)
        setSource({ kind: 'clip', src: objectUrl })
      } else if (typeof clip === 'string' && clip) setSource({ kind: 'clip', src: clip })
      else setSource(fromUrl(videoUrl))
    })()
    return () => {
      alive = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [sessionId, videoUrl])
  // 播不出來就退到下一順位：瀏覽器裡的那份 → video_url → 骨架動畫
  const onError = () =>
    setSource((prev) => {
      const next = prev?.kind === 'clip' ? fromUrl(videoUrl) : { kind: 'none' as const }
      return next.kind === 'none' ? { kind: 'none', failed: true } : next
    })
  return [source, onError]
}

function Panels({ data, sessionId }: { data: AnalysisData; sessionId: string }) {
  const t = useStrings(strings)
  const playhead = usePlayhead()
  const ctx = { ...data, sessionId, playhead }
  return (
    <div data-testid="panels" aria-label={t.panels} className="flex min-w-0 flex-col gap-(--gc-space-3)">
      {panels
        .filter((p) => p.when?.(ctx) ?? true)
        .map(({ id, Component }) => (
          <section
            key={id}
            data-panel={id}
            className="rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) p-(--gc-space-3)"
          >
            <Component ctx={ctx} />
          </section>
        ))}
    </div>
  )
}

function Ready({ data, sessionId }: { data: AnalysisData; sessionId: string }) {
  const store: PlayheadStore = useMemo(
    () =>
      createPlayhead({
        duration: data.series?.duration_sec ?? data.session.summary.duration_sec,
        reps: data.session.reps,
        // 一打開停在第一個計入的下開始（片頭常是全黑的 logo）；拖曳條仍可拉回 0
        start: firstRepStart(data.session.reps),
      }),
    [data],
  )
  useEffect(() => () => store.dispose(), [store])
  const [video, onVideoError] = useVideoSource(sessionId, data.session.media.video_url)
  return (
    <PlayheadContext value={store}>
      {/* 寬螢幕跳出外殼 40rem 的內容寬度；橫向且夠寬（900 以上）時左右兩欄，其餘上下排、影片固定在上方 */}
      <div
        data-testid="analysis"
        className="relative left-1/2 grid w-[min(calc(100vw-2rem),80rem)] -translate-x-1/2 lg:w-[min(calc(100vw-var(--gc-rail-w)-2rem),80rem)] items-start gap-(--gc-space-3) min-[900px]:landscape:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]"
      >
        <div className="sticky top-0 z-20 min-w-0 min-[900px]:landscape:top-20">
          {video && <VideoStage data={data} sessionId={sessionId} store={store} video={video} onVideoError={onVideoError} />}
        </div>
        <Panels data={data} sessionId={sessionId} />
      </div>
    </PlayheadContext>
  )
}

export default function AnalysisPage() {
  const { sessionId = '' } = useParams()
  return <Analysis key={sessionId} sessionId={sessionId} />
}

function Analysis({ sessionId }: { sessionId: string }) {
  const t = useStrings(strings)
  const state = useAnalysisData(sessionId)
  if (state.status === 'loading') return <p className="text-(--gc-muted)">{t.loading}</p>
  if (state.status === 'error')
    return (
      <div role="alert" className="flex flex-col gap-(--gc-space-1)">
        <p className="font-semibold">{t.loadFailed}</p>
        <p className="text-(length:--gc-text-sm) break-words text-(--gc-muted)">{state.message}</p>
      </div>
    )
  return <Ready data={state.data} sessionId={sessionId} />
}
