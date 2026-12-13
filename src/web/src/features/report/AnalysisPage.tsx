import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useParams } from 'react-router'
import { Details, Panel } from '@/components/hud/blocks'
import { currentSource } from '@/lib/api/source'
import { useStrings } from '@/lib/i18n'
import { firstRepStart } from './frames'
import { panels, type PanelCtx, type PanelDef } from './panels'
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

/** 一個面板：外掛點收集到的 PanelDef 包一層，data-panel 給測試與「加面板只加檔」用。 */
function PanelSlot({ def, ctx }: { def: PanelDef; ctx: PanelCtx }) {
  const { id, Component } = def
  return (
    <div data-panel={id}>
      <Component ctx={ctx} />
    </div>
  )
}

/**
 * 右側（手機是影片下面）HUD 面板（ROY-782 總結頁）：main 的面板照 order 排（分數＋一段總結 → 做得好／要改 → 每一下），
 * details 的面板收在最後的「進階」裡，預設收起來（通過率、AI 原句與查核、每下小卡、檢查清單、看不到的、MCP、角度與曲線、數字、模型與耗時）。
 * 「進階」收起時看得到的標題也算主畫面：不寫查核字樣（ROY-782 驗收；e2e report-hud.spec 會擋）。
 */
function Panels({ data, sessionId }: { data: AnalysisData; sessionId: string }) {
  const t = useStrings(strings)
  const playhead = usePlayhead()
  const ctx: PanelCtx = { ...data, sessionId, playhead }
  const shown = panels.filter((p) => p.when?.(ctx) ?? true)
  const details = shown.filter((p) => p.zone === 'details')
  return (
    <Panel className="lg:h-full">
      <div data-testid="panels" aria-label={t.panels}>
        {shown
          .filter((p) => p.zone !== 'details')
          .map((p) => (
            <PanelSlot key={p.id} def={p} ctx={ctx} />
          ))}
        {details.length > 0 && (
          <div data-testid="details">
            <Details title={t.details}>
              {details.map((p) => (
                <PanelSlot key={p.id} def={p} ctx={ctx} />
              ))}
            </Details>
          </div>
        )}
      </div>
    </Panel>
  )
}

/**
 * 外殼頁首的下緣（CSS px）：分析畫面在寬螢幕固定在頁首下面、手機的影片黏在頁首下面。
 * 頁首在 App 外殼裡（不在這個畫面），所以量 main 的上緣（main 緊接在頁首之後）。
 */
function useShellTop() {
  const ref = useRef<HTMLDivElement>(null)
  const [top, setTop] = useState(0)
  useLayoutEffect(() => {
    const main = ref.current?.closest('main')
    if (!main) return
    const measure = () => setTop(Math.max(0, Math.round(main.getBoundingClientRect().top + window.scrollY)))
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [])
  return [ref, top] as const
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
  const [ref, top] = useShellTop()
  return (
    <PlayheadContext value={store}>
      {/*
        轉播 HUD 版面（Spec「報告頁」）：寬度 ≥ 1024 固定在頁首下面，左邊影片舞台填滿、右邊 440 px 面板自己捲；
        「開始休息」那一條在最下面，扣掉它的高度。更窄時影片在上（16:9，黏在頁首下面）、面板在下，跟著頁面捲。
      */}
      <div
        ref={ref}
        data-testid="analysis"
        style={{ '--gc-report-top': `${top}px` } as CSSProperties}
        className="-mx-(--gc-space-4) -mt-(--gc-space-6) flex flex-col lg:fixed lg:top-(--gc-report-top) lg:right-0 lg:bottom-(--gc-rest-dock) lg:left-(--gc-rail-w) lg:m-0 lg:flex-row"
      >
        <div className="sticky top-(--gc-report-top) z-20 min-w-0 bg-(--gc-stage) lg:static lg:flex-1">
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
