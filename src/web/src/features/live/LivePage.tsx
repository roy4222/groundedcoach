/**
 * 即時頁（ROY-764，Spec ROY-754「即時模式」）：選好動作就開鏡頭、瀏覽器裡跑骨架與數次數；做完一組自動交給 AI 教練，
 * 查核過的建議直接出現在右側面板。版面照原型 LivePage：右上角小人、齒輪選單（模型、平滑、fps）、左下「結束這組」與倒數提示。
 * - `/live` 沒帶動作：顯示選動作卡片。`/live/:exerciseId`：直播。換動作＝整個重掛（錄到一半的片段丟掉）。
 * - 來源：鏡頭（預設）、範例影片（只有授權的 Kimmerle 彎舉側面片，`scripts/pose-assets.ts --sample` 放進 public/pose/samples）。
 * - 開發模式（e2e 用）：`?pose=<骨架點夾具網址>&speed=<倍速>&idle=<秒>` 改用重播骨架點來源，不開鏡頭、不載 MediaPipe。
 */
import { ChevronLeft, Radio, Settings2, Square, TriangleAlert } from 'lucide-react'
import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { PATHS, toPath } from '@/app/paths'
import { useSetting } from '@/app/user'
import { Figure as FigureCard } from '@/components/figure/Figure'
import { ExercisePicker } from '@/components/figure/ExercisePicker'
import { Stage } from '@/components/hud/Stage'
import type { Bone, Marker } from '@/components/hud/skeleton'
import { useGet } from '@/lib/api/useGet'
import { cameraErrorKind } from '@/lib/camera/camera'
import { emit } from '@/lib/events'
import { useLang, useStrings } from '@/lib/i18n'
import { LANDMARK } from '@/lib/live/engine'
import { EXERCISES } from '@/lib/live/exercises'
import type { ModelSize } from '@/lib/live/sources/landmarker'
import { createReplaySource } from '@/lib/live/sources/replay'
import { createCameraSource, createVideoSource } from '@/lib/live/sources/videoPose'
import type { ExerciseId, PoseFrame, Side } from '@/lib/live/types'
import { setSetting } from '@/lib/settings'
import { LivePanel } from './LivePanel'
import { placeholderSegment, recordStream } from './recorder'
import { LiveSession, type SessionSnapshot } from './session'
import { isLowFps, statsText } from './stats'
import strings, { fill } from './strings'
import { useCoach } from './useCoach'

type SourceKind = 'camera' | 'sample' | 'replay'
type T = Record<keyof typeof strings.en, string>

/** 有授權的範例片（docs/standards/SOURCES.md）；沒有範例片的動作不顯示「範例」。 */
const SAMPLES: Partial<Record<ExerciseId, string>> = {
  bicep_curl: '/pose/samples/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4',
}
/**
 * 齒輪選單只列實際有檔的模型：vite.config.ts 開 dev server、建置時掃 public/pose/models（scripts/pose-models.ts）。
 * 部署版只放 lite＋full，heavy 不列（以前照樣列，選了就「開不起來：pose model missing」）。
 */
const MODELS = String(import.meta.env.VITE_POSE_MODELS ?? '')
  .split(',')
  .filter((m): m is ModelSize => m === 'lite' || m === 'full' || m === 'heavy')
const DEFAULT_MODEL: ModelSize = MODELS.includes('full') || MODELS.length === 0 ? 'full' : MODELS[0]
const CHIP = 'rounded-md bg-(--gc-stage)/70 px-2 py-1 text-xs backdrop-blur'
const Figure = memo(FigureCard)

const isExercise = (id: string | undefined): id is ExerciseId => id !== undefined && Object.hasOwn(EXERCISES, id)

export default function LivePage() {
  const { exerciseId } = useParams()
  return isExercise(exerciseId) ? <LiveView key={exerciseId} exercise={exerciseId} /> : <PickView />
}

function PickView() {
  const t = useStrings(strings)
  const navigate = useNavigate()
  const { search } = useLocation()
  return (
    <section className="flex flex-col gap-(--gc-space-4)">
      <header>
        <h1 className="font-num text-[44px] leading-none font-bold tracking-wide uppercase">{t.pickTitle}</h1>
        <p className="mt-2 text-(--gc-muted)">{t.pickIntro}</p>
      </header>
      <ExercisePicker onPick={(id) => navigate({ pathname: toPath(PATHS.live, { exerciseId: id }), search })} />
    </section>
  )
}

const WIDE = '(min-width: 1024px)'
function useWide() {
  return useSyncExternalStore(
    (cb) => {
      const m = matchMedia(WIDE)
      m.addEventListener('change', cb)
      return () => m.removeEventListener('change', cb)
    },
    () => matchMedia(WIDE).matches,
  )
}

async function fetchClip(url: string): Promise<Blob> {
  const res = await fetch(url)
  if (!res.ok || res.headers.get('content-type')?.includes('text/html')) throw new Error(`sample missing: ${url}`)
  return res.blob()
}

function LiveView({ exercise }: { exercise: ExerciseId }) {
  const t = useStrings(strings)
  const wide = useWide()
  const { search } = useLocation()
  const [params] = useSearchParams()
  // 開發模式才認：重播骨架點、倍速、自動結束秒數（e2e 用；正式建置一律鏡頭）
  const replay = import.meta.env.DEV ? params.get('pose') : null
  const speed = Number(params.get('speed')) || 1
  const idleSec = (import.meta.env.DEV && Number(params.get('idle'))) || undefined
  const sample = SAMPLES[exercise]

  const [kind, setKind] = useState<SourceKind>(replay ? 'replay' : 'camera')
  const [model, setModel] = useState<ModelSize>(DEFAULT_MODEL)
  const [smoothing, setSmoothing] = useState(true)
  const [gear, setGear] = useState(false)
  const [video, setVideo] = useState<HTMLVideoElement | null>(null)
  const [session, setSession] = useState<LiveSession | null>(null)
  const [declined, setDeclined] = useState(false)
  const consent = useSetting('consentCloud')
  const consentRef = useRef(consent)
  const sampleSent = useRef(false)
  const [sentOnce, setSentOnce] = useState(false)
  const { state: coach, submit } = useCoach(exercise)
  // 動作名稱照目錄（P2-11：總覽、上傳、報告都用目錄的名稱）；目錄沒載到、或名稱就是代號時用字串檔
  const lang = useLang()
  const entry = useGet<z.output<typeof Catalog>>('/api/exercises').data?.exercises.find((e) => e.id === exercise)
  const name = entry && entry.name[lang] !== exercise ? entry.name[lang] : t[`ex_${exercise}`]

  useEffect(() => {
    if (kind !== 'replay' && !video) return
    const media = { video: video ?? undefined, model, smoothing }
    const camera = kind === 'camera' ? createCameraSource(media) : null
    const source = camera ?? (kind === 'replay' ? createReplaySource({ fixture: replay!, speed }) : createVideoSource({ ...media, src: sample, loop: false }))
    const record = camera ? () => recordStream(camera.stream) : kind === 'replay' ? placeholderSegment : null
    const s = new LiveSession({
      exercise,
      source,
      rule: kind === 'sample' ? 'lap' : 'idle',
      record,
      idleSec,
      onSet: ({ reason, reps, clip }) => {
        if (reason === 'lap') {
          // 範例影片每次進頁面只送一次（整支片）
          if (sampleSent.current) return
          sampleSent.current = true
          setSentOnce(true)
          clip = consentRef.current && sample ? fetchClip(sample) : null
        }
        emit('set_end', { exercise, reps })
        void submit(clip, reps)
      },
    })
    s.setRecording(consentRef.current)
    setSession(s)
    void s.start()
    // 範例影片只播一輪：播完由來源的 onEnd 交出這一組（session.onEnd），畫面停在這組的次數。
    // 以前循環播放，倒回開頭就歸零重數，右邊卻還是上一輪的報告，看起來像次數對不上。
    return () => s.dispose()
  }, [exercise, kind, model, smoothing, video, replay, speed, idleSec, sample, submit])

  useEffect(() => {
    consentRef.current = consent
    session?.setRecording(consent)
  }, [session, consent])

  const snap = useSyncExternalStore(session?.subscribe ?? NO_SUB, session?.getSnapshot ?? NO_SNAP)
  const reps = snap.analysis?.reps.length ?? 0
  const lowFps = isLowFps(snap)
  const consentBar = <ConsentBar t={t} consent={consent} declined={declined} onDecline={() => setDeclined(true)} />

  // 一組結束時全域的休息倒數浮在底部：它設 `--gc-rest-space`（面板頂端離畫面底的距離），這頁的底收到它上方，
  // 不讓倒數蓋住面板的建議（倒數關掉就回到導覽列上方）。
  return (
    <div
      data-testid="live-page"
      data-now={snap.now.toFixed(1)}
      className="fixed inset-x-0 top-0 bottom-[var(--gc-rest-space,var(--gc-nav-height))] z-20 flex flex-col overflow-y-auto bg-(--gc-page) text-(--gc-fg) lg:bottom-[var(--gc-rest-space,0px)] lg:left-(--gc-rail-w) lg:flex-row lg:overflow-hidden"
    >
      <LiveStage session={session} exercise={exercise} side={snap.analysis?.side} mirror={kind === 'camera'} mediaSize={snap.size} wide={wide} videoRef={setVideo}>
        <div className="absolute top-3 left-3 flex max-w-[calc(100%-6rem)] flex-wrap items-center gap-2 lg:max-w-[calc(100%-13rem)]">
          <Link to={{ pathname: toPath(PATHS.live), search }} aria-label={t.changeExercise} className={`${CHIP} flex items-center gap-1 pl-1 text-sm hover:bg-(--gc-stage)`}>
            <ChevronLeft aria-hidden className="size-4" /> {name}
          </Link>
          <span className="rounded-md bg-(--gc-fix) px-2 py-1 text-xs font-bold tracking-wider text-(--gc-stage)">{t.live}</span>
          {kind !== 'replay' && sample && (
            <div role="group" aria-label={t.sourceLabel} className="inline-flex rounded-lg bg-(--gc-stage)/70 p-0.5 text-xs backdrop-blur">
              {(['camera', 'sample'] as const).map((k) => (
                <button key={k} type="button" aria-pressed={k === kind} onClick={() => setKind(k)} className={`rounded-md px-2.5 py-1 ${k === kind ? 'bg-(--gc-fg) text-(--gc-stage)' : 'opacity-70'}`}>
                  {t[`src_${k}`]}
                </button>
              ))}
            </div>
          )}
          {/* Pi 串流（P1-6 的入口）：頁面在另一張票做，還沒合進來時點了會回首頁 */}
          <Link to={`/stream/${exercise}`} data-testid="live-pi-link" className={`${CHIP} flex items-center gap-1 hover:bg-(--gc-stage)`}>
            <Radio aria-hidden className="size-3.5" /> {t.piStream}
          </Link>
          <button type="button" aria-label={t.gear} aria-expanded={gear} onClick={() => setGear(!gear)} className={`${CHIP} grid size-7 place-items-center p-0`}>
            <Settings2 aria-hidden className="size-4" />
          </button>
        </div>
        {gear && (
          <div data-testid="live-gear" className="absolute top-14 left-3 z-10 rounded-lg bg-(--gc-stage)/85 p-3 text-xs backdrop-blur">
            {kind !== 'replay' && (
              <>
                <div className="mb-1 opacity-60">{t.model}</div>
                <div className="mb-2 flex gap-1">
                  {MODELS.map((m) => (
                    <button key={m} type="button" aria-pressed={m === model} onClick={() => setModel(m)} className={`rounded px-2 py-1 ${m === model ? 'bg-(--gc-fg) text-(--gc-stage)' : 'bg-(--gc-fg)/10'}`}>
                      {m}
                    </button>
                  ))}
                  <button type="button" aria-pressed={smoothing} onClick={() => setSmoothing(!smoothing)} className={`rounded px-2 py-1 ${smoothing ? 'bg-(--gc-fg) text-(--gc-stage)' : 'bg-(--gc-fg)/10'}`}>
                    {t.smoothing}
                  </button>
                </div>
              </>
            )}
            <div data-testid="live-stats" className="font-num text-sm opacity-80">
              {statsText(t, snap)}
            </div>
            {lowFps && (
              <p data-testid="live-low-fps" role="status" className="mt-1 flex items-center gap-1 text-(--gc-fix)">
                <TriangleAlert aria-hidden className="size-3.5 shrink-0" /> {t.lowFps}
              </p>
            )}
          </div>
        )}
        <div className="absolute top-3 right-3 flex flex-col items-end gap-1">
          <Figure exerciseId={exercise} size={wide ? 150 : 64} />
          <span className={`${CHIP} py-0.5 text-[11px]`}>{t.figure}</span>
        </div>
        <StageMessage t={t} session={session} snap={snap} exercise={exercise} />
        {/* 左下：結束這組、提示、錄影中；範例片的版權字寬螢幕放同一列最右邊，手機放到影片下面（P2-10：不再和提示疊在一起） */}
        <div className="absolute inset-x-3 bottom-3 flex flex-wrap items-center gap-2">
          {kind !== 'sample' && (
            <button
              type="button"
              disabled={reps === 0}
              onClick={() => session?.endSet('manual')}
              className="flex items-center gap-2 rounded-full bg-(--gc-fg) px-4 py-2 text-sm font-semibold text-(--gc-stage) disabled:opacity-40"
            >
              <Square aria-hidden className="size-3.5 fill-current" /> {t.endSet}
            </button>
          )}
          <span data-testid="live-hint" data-countdown={snap.countdown ?? undefined} className={`${CHIP} rounded-full px-3 py-1.5`}>
            {kind === 'sample' ? (sentOnce ? t.hintSampleSent : t.hintSample) : snap.countdown !== null ? fill(t.hintCountdown, { sec: snap.countdown }) : t.hintStart}
          </span>
          {snap.recording && (
            <span data-testid="live-rec" className={`${CHIP} flex items-center gap-1.5 rounded-full px-2.5 py-1.5`}>
              <span className="size-2 animate-pulse rounded-full bg-(--gc-fix)" /> {t.recording}
            </span>
          )}
          {kind === 'sample' && wide && (
            <span data-testid="live-credit" className={`${CHIP} ml-auto text-[11px] opacity-80`}>
              {t.sampleCredit}
            </span>
          )}
        </div>
      </LiveStage>
      {kind === 'sample' && !wide && (
        <p data-testid="live-credit" className="shrink-0 bg-(--gc-stage) px-3 py-1 text-right text-[11px] opacity-80">
          {t.sampleCredit}
        </p>
      )}
      <LivePanel exercise={exercise} name={name} snap={snap} coach={coach} consent={consentBar} lapDone={kind === 'sample' && sentOnce} />
    </div>
  )
}

const EMPTY: SessionSnapshot = { state: 'starting', error: null, analysis: null, times: [], now: 0, countdown: null, recording: false, stats: { fps: 0, msPerFrame: null }, size: null }
const NO_SNAP = () => EMPTY
const NO_FRAME = () => null
const NO_SUB = () => () => {}

/**
 * 手機的舞台高（P2-10）：影片照自己的比例整支放得下（object-contain、置中，不裁頭腳），上下再各留 3.5rem 給疊在上面的
 * 按鈕列和提示列，人不會被它們蓋住；直式鏡頭太高時最多 65dvh。還不知道影片尺寸時先當 16:9。
 * 留白不能再多：一組結束跳出休息倒數時，AI 教練的第二句要在第一個畫面裡（live.spec 390x844）。
 */
function stageHeight(media: { w: number; h: number } | null): string {
  const ratio = media && media.w > 0 && media.h > 0 ? media.h / media.w : 9 / 16
  return `min(calc(100vw * ${Number(ratio.toFixed(4))} + 7rem), 65dvh)`
}

/** 影片疊骨架：每一幀都重畫骨架，但只有這個元件跟著每幀重畫（面板每 0.15 秒）。 */
function LiveStage(props: {
  session: LiveSession | null
  exercise: ExerciseId
  side: Side | undefined
  mirror: boolean
  mediaSize: { w: number; h: number } | null
  wide: boolean
  videoRef: (v: HTMLVideoElement | null) => void
  children: ReactNode
}) {
  const { session, exercise, side } = props
  const frame: PoseFrame | null = useSyncExternalStore(session?.subscribeFrame ?? NO_SUB, session?.getFrame ?? NO_FRAME)
  const points = useMemo(() => frame?.p?.map(([x, y, vis]) => ({ x, y, vis })) ?? null, [frame])
  // ①主角度在中間那個點、②穩定度（彎舉的上臂看肩，其他動作的軀幹看髖）、③主角度末端的點；主角度那兩段加粗
  const { highlight, markers } = useMemo(() => {
    if (!side) return { highlight: undefined, markers: undefined }
    const k = side === 'left' ? 0 : 1
    const cfg = EXERCISES[exercise]
    const [a, b, c] = cfg.joints.map((j) => LANDMARK[j][k])
    const two = cfg.stability === 'upper_arm' ? LANDMARK.shoulder[k] : LANDMARK.hip[k]
    return { highlight: [[a, b], [b, c]] as Bone[], markers: [{ n: 1, idx: b }, { n: 2, idx: two }, { n: 3, idx: c }] as Marker[] }
  }, [exercise, side])
  return (
    <Stage
      points={points}
      highlight={highlight}
      markers={markers}
      mirror={props.mirror}
      mediaSize={props.mediaSize ?? undefined}
      videoRef={props.videoRef}
      style={props.wide ? undefined : { height: stageHeight(props.mediaSize) }}
      className="w-full shrink-0 lg:h-full lg:w-auto lg:min-w-0 lg:flex-1"
    >
      {props.children}
    </Stage>
  )
}

/** 舞台中間的狀態：開不了、找不到人、找手臂（腿）中。 */
function StageMessage({ t, session, snap, exercise }: { t: T; session: LiveSession | null; snap: SessionSnapshot; exercise: ExerciseId }) {
  const frame = useSyncExternalStore(session?.subscribeFrame ?? NO_SUB, session?.getFrame ?? NO_FRAME)
  let text: string | null = null
  if (snap.state === 'error') {
    const kind = cameraErrorKind(snap.error)
    text = kind === 'unknown' ? fill(t.sourceErr, { msg: snap.error instanceof Error ? snap.error.message : String(snap.error) }) : t[`camErr_${kind}`]
  } else if (frame && !frame.p) text = t.noPerson
  else if (frame && snap.analysis && snap.analysis.angle.at(-1) == null) text = EXERCISES[exercise].joints.includes('knee') ? t.findLegs : t.findArm
  if (!text) return null
  return (
    <p role={snap.state === 'error' ? 'alert' : 'status'} data-testid="live-stage-msg" className="absolute inset-x-6 top-1/2 mx-auto w-fit max-w-md -translate-y-1/2 rounded-lg bg-(--gc-stage)/80 px-4 py-2 text-center text-sm">
      {text}
    </p>
  )
}

/** 同意列：骨架和數次數不需要同意；錄影送雲端要先同意一次（記在這個瀏覽器，上傳頁共用）。不同意：只有即時提示。 */
function ConsentBar({ t, consent, declined, onDecline }: { t: T; consent: boolean; declined: boolean; onDecline: () => void }) {
  if (consent) return null
  const agree = () => setSetting('consentCloud', true)
  const button = 'rounded-md px-3 py-1.5 text-sm font-semibold'
  if (declined)
    return (
      <div data-testid="live-consent" data-state="declined" className="mb-3 flex items-center justify-between gap-3 rounded-lg border border-current/15 px-3 py-2 text-sm">
        <span className="opacity-80">{t.declined}</span>
        <button type="button" onClick={agree} className={`${button} shrink-0 border border-(--gc-accent) text-(--gc-accent)`}>
          {t.consentChange}
        </button>
      </div>
    )
  return (
    <section data-testid="live-consent" data-state="ask" aria-label={t.consentTitle} className="mb-3 rounded-lg border border-(--gc-accent) p-3 text-sm">
      <h2 className="font-semibold">{t.consentTitle}</h2>
      <p className="mt-1 opacity-80">{t.consentBody}</p>
      <p className="mt-1 text-xs opacity-60">{t.consentLocal}</p>
      <div className="mt-2 flex gap-2">
        <button type="button" onClick={agree} className={`${button} bg-(--gc-accent) text-(--gc-accent-fg)`}>
          {t.consentYes}
        </button>
        <button type="button" onClick={onDecline} className={`${button} border border-current/20`}>
          {t.consentNo}
        </button>
      </div>
    </section>
  )
}
