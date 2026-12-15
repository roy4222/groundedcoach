/**
 * 即時頁（ROY-764，Spec ROY-754「即時模式」）：選好動作就開鏡頭、瀏覽器裡跑骨架與數次數；做完一組自動交給 AI 教練，
 * 查核回來只在教練泡泡講一句總結。版面照原型 LivePage：右上角小人、齒輪選單（模型、平滑、fps、聲音）、左下「結束並看總結」與計時。
 * ROY-781（邊做邊給回饋，第 1 階段：畫面）：每結算一下，畫面中央跳出次數（綠＋煙火／紅／灰），教練泡泡換成這一下的那一句，
 * 做對播英文稱讚詞；做的時候循環播背景音樂。「結束並看總結」鏡頭和範例片都有：有數到就送分析、查核回來直接帶去報告頁，0 下就直接停。
 * 進來先顯示大的 Start：按下去倒數 3、2、1、GO（每拍一聲嗶）才開始計次、計時、播音樂；範例片 GO 之後才開始播。
 * 做的時候可以暫停（影片、計時、計次、音樂都停）。重播骨架點（開發、e2e）不用按 Start。
 * ROY-781 第 3a 階段：同意送雲端後，每結算一下就把這一下的 3 張關鍵幀和規則結果送後端問決策模型（`./repJudge`）。
 * 次數照樣馬上跳；顏色、分數、Coach G 的反應等模型最多 1.5 秒，只有兩邊都說錯才算錯。沒同意就不送，和以前一樣。
 * ROY-796（Boss 12/14）：模型還沒回時泡泡寫「第 N 下：判斷中…」、定案才稱讚或糾正（每句帶第幾下）；做錯念建議句的預錄語音；
 * 細節預設打開；左邊導覽列的 AI 流程紀錄入口跟著這組（`@/lib/live/liveLog`）；暫停時組間休息倒數也停（`live_pause` 事件）。
 * - `/live` 沒帶動作：顯示選動作卡片。`/live/:exerciseId`：直播。換動作＝整個重掛（錄到一半的片段丟掉）。
 * - 來源：鏡頭（預設）、範例影片（只有授權的 Kimmerle 彎舉側面片，`scripts/pose-assets.ts --sample` 放進 public/pose/samples）。
 * ROY-796 第 2 個 PR：到位就先送幀（peak，結算時送 final，`./repJudge`）；做到一半的提醒放在泡泡下面（不出聲）；
 * 做對時有整組趨勢就講趨勢句（念語音第 2 批，檔不在就念稱讚詞）；查核回來念整組總結（不寫數字的版本，檔不在不出聲）；
 * 教練參考使用者背景（Profile：程度、傷病）。
 * - 開發模式（e2e 用）：`?pose=<骨架點夾具網址>&speed=<倍速>&idle=<秒>` 改用重播骨架點來源，不開鏡頭、不載 MediaPipe；
 *   重播不用按 Start，加 `&gate=1` 才照樣要按（測 Start、倒數、暫停用）。`&judgeWait=<毫秒>` 改等模型多久（正式建置一律 1.5 秒）；
 *   `&peak=0` 不送 peak（量「不送 peak」的延遲用，正式建置一律送）。
 */
import { ChevronLeft, Pause, Play, Radio, RotateCcw, Settings2, Square, TriangleAlert } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { PATHS, toPath } from '@/app/paths'
import { useSetting } from '@/app/user'
import { CoachG, type CoachGReaction, type LookAt } from '@/components/coach/CoachG'
import { ExercisePicker } from '@/components/figure/ExercisePicker'
import { Stage } from '@/components/hud/Stage'
import type { Bone, Marker } from '@/components/hud/skeleton'
import { useGet } from '@/lib/api/useGet'
import { cameraErrorKind } from '@/lib/camera/camera'
import { emit } from '@/lib/events'
import { useLang, useStrings } from '@/lib/i18n'
import { LANDMARK } from '@/lib/live/engine'
import { EXERCISES } from '@/lib/live/exercises'
import { NO_QUESTION_BANK } from '@/lib/live/repJudge'
import type { ModelSize } from '@/lib/live/sources/landmarker'
import { createReplaySource } from '@/lib/live/sources/replay'
import { createCameraSource, createVideoSource } from '@/lib/live/sources/videoPose'
import type { ExerciseId, PoseFrame, Side } from '@/lib/live/types'
import { setCurrentLiveLog, setLivePageOpen } from '@/lib/live/liveLog'
import { extraCueUrls, liveCueUrls } from '@/lib/coach/cueVoice'
import { coachProfile } from '@/lib/coach/insights'
import { setSummaryVoice } from '@/lib/coach/live'
import { setSetting } from '@/lib/settings'
import { useProfile } from '@/features/profile/api'
import { LiveAudio, useSoundPref } from './audio'
import { bubbleLine, clock, midAlert } from './bubble'
import { LivePanel } from './LivePanel'
import { placeholderSegment, recordStream } from './recorder'
import { FigureBox } from './FigureBox'
import { RepPop } from './RepPop'
import { judgeWaitMs, peakOn, RepJudge } from './repJudge'
import { LiveSession, type SessionSnapshot } from './session'
import { isLowFps, statsText } from './stats'
import strings, { fill } from './strings'
import { useCoach } from './useCoach'
import { useRepFeed, type AskModel, type PeakModel, type RepEvent } from './useRepFeed'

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
const NUM_CLASS = 'font-(family-name:--gc-font-num) font-bold leading-none tabular-nums'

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
  // Start → 3、2、1、GO → 開始做；暫停。重播骨架點（e2e）直接開始，開發模式加 `&gate=1` 才照樣要按 Start
  const gated = kind !== 'replay' || (import.meta.env.DEV && params.get('gate') === '1')
  const [phase, setPhase] = useState<'ready' | 'count' | 'go'>(gated ? 'ready' : 'go')
  const [count, setCount] = useState<number | null>(null)
  const [paused, setPaused] = useState(false)
  const phaseRef = useRef(phase)
  const pausedRef = useRef(paused)
  const countTimers = useRef<ReturnType<typeof setTimeout>[]>([])
  const { state: coach, submit } = useCoach(exercise)
  // 「結束並看總結」：no 還在做；sent 有東西在分析（或已經分析好），查核回來就帶去報告頁；empty 0 下、什麼都沒送
  const [stopped, setStopped] = useState<'no' | 'sent' | 'empty'>('no')
  // 「重新開始」：換一個新的 session（同一個動作、同一個來源）
  const [run, setRun] = useState(0)
  const navigate = useNavigate()
  const [voiceOn, setVoiceOn] = useSoundPref('voice')
  const [musicOn, setMusicOn] = useSoundPref('music')
  const [audio] = useState(() => new LiveAudio())
  // 動作名稱照目錄（P2-11：總覽、上傳、報告都用目錄的名稱）；目錄沒載到、或名稱就是代號時用字串檔
  const lang = useLang()
  const entry = useGet<z.output<typeof Catalog>>('/api/exercises').data?.exercises.find((e) => e.id === exercise)
  const name = entry && entry.name[lang] !== exercise ? entry.name[lang] : t[`ex_${exercise}`]
  // 每一下問決策模型（這一頁一個動作一個）：同意了才留關鍵幀、才送。等多久只有開發模式能用 ?judgeWait 改（e2e 不靠機器快慢）
  const [judge] = useState(() => new RepJudge(exercise, { waitMs: judgeWaitMs(params.get('judgeWait'), import.meta.env.DEV), peak: peakOn(params.get('peak'), import.meta.env.DEV) }))
  useEffect(() => {
    judge.open()
    return () => judge.dispose()
  }, [judge])
  useEffect(() => judge.setConsent(consent), [judge, consent])
  const judgeSnap = useSyncExternalStore(judge.subscribe, judge.getSnapshot)
  // AI 流程紀錄的連結：這組拿過 200 就是這組；還沒有就是上一組（寫明「上一組」）
  const logKey = judgeSnap.logSetKey ?? judgeSnap.prevLogSetKey
  // 左邊導覽列的 AI 流程紀錄入口（ROY-796）：這組拿過 200 才直接進這組，不然進入口頁；離開即時頁就清掉
  useEffect(() => setCurrentLiveLog(judgeSnap.logSetKey ? { key: judgeSnap.logSetKey, exercise } : null), [judgeSnap.logSetKey, exercise])
  useEffect(() => {
    // 即時頁開著時導覽列的 AI 流程用新分頁開（審查 P2-3：同分頁切過去，這組做到一半的就丟了）
    setLivePageOpen(true)
    return () => {
      setLivePageOpen(false)
      setCurrentLiveLog(null)
    }
  }, [])
  const ask = useCallback<AskModel>((n, rep) => judge.ask(n, rep), [judge])
  const peak = useCallback<PeakModel>((n, at) => judge.peak(n, at), [judge])
  const nextSetKey = useCallback(() => judge.newSet(), [judge])
  // 使用者背景（ROY-796 C）：讀不到、還沒讀到都當新手、無傷病（和後端「還沒填背景」的預設一樣）
  const userProfile = useProfile().profile
  const profile = useMemo(() => coachProfile(userProfile), [userProfile])

  useEffect(() => {
    if (kind !== 'replay' && !video) return
    const media = { video: video ?? undefined, model, smoothing }
    const camera = kind === 'camera' ? createCameraSource(media) : null
    const source = camera ?? (kind === 'replay' ? createReplaySource({ fixture: replay!, speed }) : createVideoSource({ ...media, src: sample, loop: false }))
    const record = camera ? () => recordStream(camera.stream) : kind === 'replay' ? placeholderSegment : null
    // 關鍵幀：鏡頭、範例片畫 <video>；重播骨架點沒有影片，畫骨架。新的 session＝新的一組（新的 set_key）
    judge.setMedia(kind === 'replay' ? { kind: 'skeleton', size: () => source.size() } : video ? { kind: 'video', video } : null)
    judge.newSet()
    const s = new LiveSession({
      exercise,
      source,
      rule: kind === 'sample' ? 'lap' : 'idle',
      record,
      idleSec,
      // 帶最近一次重算的階段：沒有一下在做時候選幀只留最近 1.5 秒（省記憶體）
      onFrame: (f, phase) => judge.capture(f, phase),
      onSet: ({ reps, clip }) => {
        if (kind === 'sample') {
          // 範例影片每次進頁面只送一次（整支片；播到一半按「結束並看總結」也是送整支，後端照整支片數）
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
    if (phaseRef.current !== 'go' || pausedRef.current) s.pause()
    setSession(s)
    void s.start()
    // 範例影片只播一輪：播完由來源的 onEnd 交出這一組（session.onEnd），畫面停在這組的次數。
    // 以前循環播放，倒回開頭就歸零重數，右邊卻還是上一輪的報告，看起來像次數對不上。
    return () => s.dispose()
  }, [exercise, kind, model, smoothing, video, replay, speed, idleSec, sample, submit, run, judge])

  useEffect(() => {
    consentRef.current = consent
    session?.setRecording(consent)
  }, [session, consent])

  const snap = useSyncExternalStore(session?.subscribe ?? NO_SUB, session?.getSnapshot ?? NO_SNAP)
  const reps = snap.analysis?.reps.length ?? 0
  const lowFps = isLowFps(snap)
  const lapDone = kind === 'sample' && sentOnce

  // Start、暫停 → session 和範例片：Start 之前、倒數中、暫停時，幀不算進這組；範例片先停在開頭
  const heldPlay = useRef(false)
  useEffect(() => {
    phaseRef.current = phase
    pausedRef.current = paused
    if (!session) return
    if (phase === 'go' && !paused) session.resume()
    else session.pause()
    if (kind !== 'sample' || !video) return
    if (phase === 'go' && !paused && heldPlay.current) {
      heldPlay.current = false
      void video.play().catch(() => {})
    }
    if (paused && !video.paused) {
      video.pause()
      heldPlay.current = true
    }
  }, [session, phase, paused, kind, video])
  // 範例片的來源載好模型就自己開始播：還沒 GO（或暫停中）就先按住
  useEffect(() => {
    if (kind !== 'sample' || !video) return
    const hold = () => {
      if (phaseRef.current === 'go' && !pausedRef.current) return
      video.pause()
      heldPlay.current = true
    }
    video.addEventListener('play', hold)
    return () => video.removeEventListener('play', hold)
  }, [kind, video])
  useEffect(() => () => countTimers.current.forEach(clearTimeout), [])
  // 暫停時全域的組間休息倒數也停（ROY-796：Boss「按了暫停，計時還在跑」——這組的計時本來就會停，跑的是休息倒數），
  // 按繼續、按結束、離開這頁就接著倒數
  const holding = paused && stopped === 'no'
  useEffect(() => {
    if (!holding) return
    emit('live_pause', { paused: true })
    return () => emit('live_pause', { paused: false })
  }, [holding])

  // 聲音：頁面打開就開 AudioContext、先下載解碼；瀏覽器擋自動播放時，第一次點或按鍵才放行
  useEffect(() => {
    audio.attach()
    const unlock = () => audio.unlock()
    const events = ['pointerdown', 'keydown', 'touchend'] as const
    for (const e of events) window.addEventListener(e, unlock, { capture: true })
    return () => {
      for (const e of events) window.removeEventListener(e, unlock, { capture: true })
      audio.detach()
    }
  }, [audio])
  useEffect(() => audio.setPrefs({ voice: voiceOn, music: musicOn }), [audio, voiceOn, musicOn])
  // 背景音樂：正在做（GO 之後、沒暫停、還沒按結束、範例片還沒播完）才播
  useEffect(() => audio.setActive(snap.state === 'live' && phase === 'go' && !paused && stopped === 'no' && !lapDone), [audio, snap.state, phase, paused, stopped, lapDone])

  // 每結算一下：中央的次數（pop，馬上跳）；有問模型的那一下等結果回來（定案），才有教練那一句和語音：
  // 做對播稱讚詞，做錯（ROY-796）念那條規則的建議句（預錄的檔不在就不出聲）；
  // 趨勢句（第 2 個 PR）念語音第 2 批的那一句，檔不在就照樣念稱讚詞
  const onRep = useCallback(
    (e: RepEvent) => {
      const s = e.say
      if (s?.kind === 'trend' && s.voice && audio.clip(s.voice, lang)) return
      if (s?.praise) audio.praise(s.praise)
      else if (s?.rule && (s.kind === 'fix' || s.kind === 'long')) audio.cue(exercise, s.rule, lang)
    },
    [audio, exercise, lang],
  )
  useEffect(() => audio.preload([...liveCueUrls(exercise, lang), ...extraCueUrls(exercise, lang)]), [audio, exercise, lang])
  const feed = useRepFeed(session, { exercise, lang, onRep, ask, peak, onSetReset: nextSetKey, profile })
  const said = feed.say?.say ? feed.say : null
  // 查核回來：念整組總結（第 2 個 PR，不寫數字的版本；泡泡那句照舊有數字）。同一組只念一次，檔不在不出聲
  const summarized = useRef<string | null>(null)
  useEffect(() => {
    if (coach.phase !== 'done' || !coach.report || summarized.current === coach.sessionId) return
    summarized.current = coach.sessionId
    const key = setSummaryVoice(coach.report, exercise)
    if (key) audio.clip(key, lang)
  }, [coach, audio, exercise, lang])
  const bubble = bubbleLine({
    say: said?.say ?? null,
    reps,
    setOver: lapDone || stopped !== 'no',
    stoppedEmpty: stopped === 'empty',
    ready: phase !== 'go' && stopped === 'no',
    paused: paused && stopped === 'no',
    judging: feed.judging,
    coach,
    t,
    lang,
  })
  // 做到一半的提醒（ROY-796 A）：泡泡下面的小字，那一下結算、暫停、這組做完就收起來；只顯示、不出聲
  const midLine = midAlert({ alert: feed.alert, reps, exercise, setOver: lapDone || stopped !== 'no', paused, t, lang })
  // Coach G：做對跳、做錯搖頭（等模型的那一下等結果回來才反應）；眼睛跟著畫面裡的人（鼻子，看不到就兩肩中點）；休息倒數時半瞇眼
  const reaction = useMemo<CoachGReaction | null>(
    () => (said?.say && said.say.tone !== 'unseen' ? { kind: said.say.tone === 'ok' ? 'good' : 'bad', id: said.settledAt } : null),
    [said],
  )
  const restRunning = useRestRunning()
  const lookAt = useCallback((): LookAt | null => {
    const f = session?.getFrame()
    const size = session?.getSnapshot().size
    if (!f?.p || !video || !size) return null
    const seen = (i: number) => (f.p![i] && f.p![i][2] >= 0.5 ? f.p![i] : null)
    const [nose, ls, rs] = [seen(0), seen(11), seen(12)]
    const pt = nose ?? (ls && rs ? [(ls[0] + rs[0]) / 2, (ls[1] + rs[1]) / 2] : null)
    if (!pt) return null
    const r = video.getBoundingClientRect()
    const scale = Math.min(r.width / size.w, r.height / size.h)
    const [w, h] = [size.w * scale, size.h * scale]
    const nx = kind === 'camera' ? 1 - pt[0] : pt[0]
    return { x: r.left + (r.width - w) / 2 + nx * w, y: r.top + (r.height - h) / 2 + pt[1] * h }
  }, [session, video, kind])
  // 寬螢幕放右邊面板最上面；手機縮小、浮在影片左下角
  const coachG = (
    <div
      data-testid="live-coach"
      data-state={coach.phase}
      data-kind={bubble.kind}
      data-reaction={reaction?.kind}
      data-reaction-rep={reaction ? said?.n : undefined}
      className={wide ? 'mb-1' : 'absolute bottom-[3.75rem] left-3 z-[6] w-[min(80%,22rem)]'}
    >
      <CoachG
        size={wide ? 92 : 52}
        showName={wide}
        compact={!wide}
        mood={restRunning ? 'sleepy' : 'idle'}
        reaction={reaction}
        lookAt={lookAt}
        say={bubble.text}
        sayTone={bubble.tone}
        sayExtra={
          <>
            {midLine && (
              <p data-testid="live-mid-alert" data-rep={midLine.n} data-rule={midLine.rule} role="status" className="relative mt-1.5 flex items-center gap-1 text-sm font-semibold text-(--gc-fix)">
                <TriangleAlert aria-hidden className="size-3.5 shrink-0" /> {midLine.text}
              </p>
            )}
            {bubble.sessionId && (
              <Link to={toPath(PATHS.report, { sessionId: bubble.sessionId })} className="relative mt-1.5 inline-block text-sm font-semibold text-(--gc-accent) hover:underline">
                {t.seeSummary}
              </Link>
            )}
          </>
        }
      />
    </div>
  )

  // 按了結束、查核回來：直接帶去這組的報告頁
  useEffect(() => {
    if (stopped === 'sent' && coach.phase === 'done') navigate(toPath(PATHS.report, { sessionId: coach.sessionId }))
  }, [stopped, coach, navigate])

  // Start：3、2、1、GO 每拍一秒、一聲嗶；GO 那一拍就開始算
  const startCountdown = () => {
    countTimers.current.forEach(clearTimeout)
    setPhase('count')
    const steps: [number, number][] = [
      [0, 3],
      [1000, 2],
      [2000, 1],
      [3000, 0],
    ]
    countTimers.current = steps.map(([ms, n]) =>
      setTimeout(() => {
        setCount(n)
        audio.beep(n ? 'tick' : 'go')
        if (!n) setPhase('go')
      }, ms),
    )
    countTimers.current.push(setTimeout(() => setCount(null), 3800))
  }
  const switchKind = (k: SourceKind) => {
    countTimers.current.forEach(clearTimeout)
    setCount(null)
    setKind(k)
    setPhase('ready')
    setPaused(false)
    setStopped('no')
  }
  const endAndReport = () => {
    if (!session) return
    const n = session.stop()
    // 0 下：不送。上一組還在分析或已經分析好，就等它、帶去它的報告；沒有就只是停下來
    const pending = coach.phase === 'uploading' || coach.phase === 'running' || coach.phase === 'done'
    setStopped(n > 0 || pending ? 'sent' : 'empty')
  }
  const restart = () => {
    setStopped('no')
    setPaused(false)
    setPhase(gated ? 'ready' : 'go')
    setRun((r) => r + 1)
  }
  // 這組的計時：第一組從 GO 起算；自動結束後的下一組等開始動才起算（ROY-796，session 的 clockFrom）
  const elapsed = snap.clockFrom != null ? snap.now - snap.clockFrom : 0
  const hint =
    kind === 'sample'
      ? wide
        ? sentOnce
          ? t.hintSampleSent
          : t.hintSample
        : sentOnce
          ? t.hintSampleSentShort
          : t.hintSampleShort
      : snap.countdown !== null
        ? fill(t.hintCountdown, { sec: snap.countdown })
        : wide
          ? t.hintStart
          : t.hintStartShort
  const consentBar = (
    <ConsentBar t={t} consent={consent} declined={declined} onDecline={() => setDeclined(true)} noModel={NO_QUESTION_BANK.has(exercise)} />
  )

  // 一組結束時全域的休息倒數浮在底部：它設 `--gc-rest-space`（面板頂端離畫面底的距離），這頁的底收到它上方，
  // 不讓倒數蓋住面板的建議（倒數關掉就回到導覽列上方）。
  return (
    <div
      data-testid="live-page"
      data-now={snap.now.toFixed(1)}
      className="fixed inset-x-0 top-0 bottom-[var(--gc-rest-space,var(--gc-nav-height))] z-20 flex flex-col overflow-y-auto bg-(--gc-page) text-(--gc-fg) lg:bottom-[var(--gc-rest-space,0px)] lg:left-(--gc-rail-w) lg:flex-row lg:overflow-hidden"
    >
      <LiveStage session={session} exercise={exercise} side={snap.analysis?.side} mirror={kind === 'camera'} mediaSize={snap.size} wide={wide} videoRef={setVideo}>
        <div className="absolute top-3 left-3 z-[8] flex max-w-[calc(100%-6rem)] flex-wrap items-center gap-2 lg:max-w-[calc(100%-13rem)]">
          <Link to={{ pathname: toPath(PATHS.live), search }} aria-label={t.changeExercise} className={`${CHIP} flex items-center gap-1 pl-1 text-sm hover:bg-(--gc-stage)`}>
            <ChevronLeft aria-hidden className="size-4" /> {name}
          </Link>
          <span className="rounded-md bg-(--gc-fix) px-2 py-1 text-xs font-bold tracking-wider text-(--gc-stage)">{t.live}</span>
          {kind !== 'replay' && sample && (
            <div role="group" aria-label={t.sourceLabel} className="inline-flex rounded-lg bg-(--gc-stage)/70 p-0.5 text-xs backdrop-blur">
              {(['camera', 'sample'] as const).map((k) => (
                <button key={k} type="button" aria-pressed={k === kind} onClick={() => switchKind(k)} className={`rounded-md px-2.5 py-1 ${k === kind ? 'bg-(--gc-fg) text-(--gc-stage)' : 'opacity-70'}`}>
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
            <div className="mb-1 opacity-60">{t.sound}</div>
            <div className="mb-2 flex gap-1">
              <button type="button" data-testid="live-voice" aria-pressed={voiceOn} onClick={() => setVoiceOn(!voiceOn)} className={`rounded px-2 py-1 ${voiceOn ? 'bg-(--gc-fg) text-(--gc-stage)' : 'bg-(--gc-fg)/10'}`}>
                {t.voice}
              </button>
              <button type="button" data-testid="live-music" aria-pressed={musicOn} onClick={() => setMusicOn(!musicOn)} className={`rounded px-2 py-1 ${musicOn ? 'bg-(--gc-fg) text-(--gc-stage)' : 'bg-(--gc-fg)/10'}`}>
                {t.music}
              </button>
            </div>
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
        <FigureBox exerciseId={exercise} wide={wide} label={t.figure} labels={{ bigger: t.figureBigger, smaller: t.figureSmaller, resize: t.figureResize }} />
        <StageMessage t={t} session={session} snap={snap} exercise={exercise} />
        <RepPop event={feed.pop} />
        {!wide && coachG}
        {phase === 'ready' && stopped === 'no' && snap.state !== 'error' && (
          <div data-testid="live-start-screen" className="absolute inset-0 z-[7] flex flex-col items-center justify-center gap-3 bg-black/50">
            <button
              type="button"
              data-testid="live-start"
              onClick={startCountdown}
              className="rounded-full bg-[#22c55e] px-14 py-5 font-num text-[44px] leading-none font-bold tracking-[0.15em] text-black uppercase shadow-[0_8px_30px_rgb(34_197_94/0.45)] transition-transform hover:scale-105 active:scale-95"
            >
              {t.start}
            </button>
            <p className="text-sm opacity-80">{t.startHint}</p>
          </div>
        )}
        {count !== null && (
          <div aria-live="assertive" data-testid="live-countdown" data-count={count} className="pointer-events-none absolute inset-0 z-[9] grid place-items-center">
            <span
              key={count}
              className={`gc-rep-pop ${NUM_CLASS} text-[clamp(110px,20vw,240px)]`}
              style={{ color: count === 0 ? '#22c55e' : count === 1 ? '#facc15' : count === 2 ? '#fb923c' : '#ef4444', textShadow: '0 6px 30px rgb(0 0 0 / 0.6)' }}
            >
              {count === 0 ? t.go : count}
            </span>
          </div>
        )}
        {paused && stopped === 'no' && (
          <div data-testid="live-paused" className="absolute inset-0 z-[7] grid place-items-center bg-black/55">
            <span className={`${NUM_CLASS} text-[clamp(44px,8vw,88px)] tracking-[0.2em] uppercase`}>{t.pausedTitle}</span>
          </div>
        )}
        {/* 左下：結束並看總結＋這組的計時（錄影中是計時前面的紅點）、提示；範例片的版權字寬螢幕放同一列最右邊，手機放到影片下面 */}
        <div className="absolute inset-x-3 bottom-3 z-[8] flex flex-wrap items-center gap-2">
          <div className="flex items-center rounded-full bg-(--gc-fg) text-sm font-semibold text-(--gc-stage)">
            {stopped === 'no' ? (
              <button type="button" data-testid="live-end" disabled={!session} onClick={endAndReport} className="flex items-center gap-1.5 rounded-l-full py-2 pr-2.5 pl-3 disabled:opacity-40">
                <Square aria-hidden className="size-3.5 fill-current" /> {t.endAndReport}
              </button>
            ) : (
              <button type="button" data-testid="live-restart" onClick={restart} className="flex items-center gap-1.5 rounded-l-full py-2 pr-2.5 pl-3">
                <RotateCcw aria-hidden className="size-3.5" /> {t.restart}
              </button>
            )}
            {stopped === 'no' && (
              <button
                type="button"
                data-testid="live-pause"
                aria-pressed={paused}
                aria-label={paused ? t.resume : t.pause}
                title={paused ? t.resume : t.pause}
                disabled={phase !== 'go' || lapDone}
                onClick={() => setPaused(!paused)}
                className="grid place-items-center border-l border-(--gc-stage)/20 px-2.5 py-2 disabled:opacity-40"
              >
                {paused ? <Play aria-hidden className="size-4 fill-current" /> : <Pause aria-hidden className="size-4 fill-current" />}
              </button>
            )}
            <span data-testid="live-elapsed" aria-label={t.elapsed} className="flex items-center gap-1.5 border-l border-(--gc-stage)/20 py-2 pr-3 pl-2.5 font-num tabular-nums">
              {snap.recording && (
                <span data-testid="live-rec" className="size-2 animate-pulse rounded-full bg-(--gc-fix)">
                  <span className="sr-only">{t.recording}</span>
                </span>
              )}
              {clock(elapsed)}
            </span>
          </div>
          <span data-testid="live-hint" data-countdown={snap.countdown ?? undefined} className={`${CHIP} rounded-full px-3 py-1.5`}>
            {hint}
          </span>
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
      <LivePanel
        exercise={exercise}
        name={name}
        snap={snap}
        coach={coach}
        consent={consentBar}
        setOver={lapDone || stopped !== 'no'}
        coachG={wide ? coachG : undefined}
        verdicts={feed.verdicts}
        judging={judgeSnap.active}
        logHref={logKey ? toPath(PATHS.agentLog, { jobId: `web-${logKey}` }) : null}
        logPrev={!judgeSnap.logSetKey}
        profile={profile}
      />
    </div>
  )
}

/** 休息倒數（全域浮層）正在跑：Coach G 半瞇眼。每 0.5 秒看一次畫面上的倒數。 */
function useRestRunning() {
  const [on, setOn] = useState(false)
  useEffect(() => {
    const id = setInterval(() => setOn(document.querySelector('[data-testid="rest-timer"][data-phase="running"]') !== null), 500)
    return () => clearInterval(id)
  }, [])
  return on
}

const EMPTY: SessionSnapshot = { state: 'starting', error: null, analysis: null, times: [], now: 0, clockFrom: null, countdown: null, recording: false, stats: { fps: 0, msPerFrame: null }, size: null }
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

/**
 * 同意列：骨架和數次數不需要同意；錄影送雲端要先同意一次（記在這個瀏覽器，上傳頁共用）。不同意：只有即時提示。
 * noModel：這個動作沒有決策模型的題庫（徒手三個，ROY-785 PR5b）：整組影片照樣上傳分析，但關鍵幀不送模型，說明照實寫。
 */
function ConsentBar({ t, consent, declined, onDecline, noModel }: { t: T; consent: boolean; declined: boolean; onDecline: () => void; noModel: boolean }) {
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
      <p className="mt-1 opacity-80" data-testid="live-consent-body">
        {noModel ? t.consentBodyNoModel : t.consentBody}
      </p>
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
