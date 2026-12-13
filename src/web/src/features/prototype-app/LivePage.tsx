/**
 * PROTOTYPE：即時訓練（版本 A）。先在選動作頁選好動作才進來（/proto/live/:ex）。
 * 鏡頭或範例影片 → 瀏覽器即時骨架、數次數、每下一句提示（前端規則）
 * → 這組做完自動交給後端 AI 教練（決策模型＋LLM＋查核），結果直接出現在右邊，不用按按鈕。
 */
import { ChevronLeft, Circle, Pause, Play, Settings2, Square } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { STAGE_ZH, useAnalyzeFlow } from './api'
import { Figure } from './figure'
import { AdviceBlock, BigNumber, Chart, CheckList, Details, Header, LiveList, MARK_COLORS, MP_BONES, NumberGrid, Panel, Phases, RepTiles, Stage, type AdviceItem } from './hud'
import { EXERCISES, EX_IDS, analyze, seen, viewAt, type Analysis, type ExId } from './live-engine'
import { usePoseStream, type ModelSize } from './pose'
import { reportAdvice, useReport } from './report-data'

type Source = 'camera' | 'classmate' | 'side'
const SOURCES: [Source, string][] = [
  ['camera', '鏡頭'],
  ['classmate', '範例：近拍'],
  ['side', '範例：側面'],
]
const fmt = (x: number | null | undefined, u = '°') => (x == null ? '—' : `${Math.round(x)}${u}`)
/** 鏡頭模式：最後一下做完幾秒沒有新的一下，就當這組結束 */
const SET_IDLE_SEC = 4

export default function LivePage() {
  const { ex: exParam = 'bicep_curl' } = useParams()
  const ex = (EX_IDS.includes(exParam as ExId) ? exParam : 'bicep_curl') as ExId
  const cfg = EXERCISES[ex]
  const [source, setSource] = useState<Source>(ex === 'bicep_curl' ? 'side' : 'camera')
  const [size, setSize] = useState<ModelSize>('full')
  const [smooth, setSmooth] = useState(true)
  const [gear, setGear] = useState(false)
  const [videoEl, setVideoEl] = useState<HTMLVideoElement | null>(null)
  const [camErr, setCamErr] = useState<string | null>(null)
  const [playing, setPlaying] = useState(true)
  const stream = useRef<MediaStream | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const chunks = useRef<Blob[]>([])
  const sentOnce = useRef(false)
  const flow = useAnalyzeFlow()

  // 接上鏡頭或範例影片
  useEffect(() => {
    const v = videoEl
    if (!v) return
    setCamErr(null)
    sentOnce.current = false
    flow.reset()
    if (source === 'camera') {
      v.removeAttribute('src')
      navigator.mediaDevices
        ?.getUserMedia({ video: { width: 1280, height: 720 }, audio: false })
        .then((s) => {
          stream.current = s
          v.srcObject = s
          void v.play()
          startRecorder()
        })
        .catch((e: Error) => setCamErr(e.message))
    } else {
      v.srcObject = null
      v.src = `/prototype-media/${source}.mp4`
      v.loop = true
      v.muted = true
      void v.play().then(() => setPlaying(true)).catch(() => setPlaying(false))
    }
    let last = 0
    const onTime = () => {
      if (source !== 'camera' && v.currentTime + 1 < last && last > (v.duration || 0) - 1.5) loopEnd.current()
      last = v.currentTime
    }
    v.addEventListener('timeupdate', onTime)
    return () => {
      v.removeEventListener('timeupdate', onTime)
      recorder.current?.state === 'recording' && (recorder.current.onstop = null, recorder.current.stop())
      stream.current?.getTracks().forEach((tr) => tr.stop())
      stream.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source, videoEl])

  const pose = usePoseStream(videoEl, { size, smooth, clock: source === 'camera' ? 'wall' : 'video', enabled: true })

  const [an, setAn] = useState<Analysis | null>(null)
  useEffect(() => {
    setAn(null)
    const id = setInterval(() => {
      const fs = pose.frames.current
      if (fs.length && pose.w) setAn(analyze(ex, fs.slice(), pose.w, pose.h))
    }, 150)
    return () => clearInterval(id)
  }, [ex, pose.version, pose.w, pose.h, pose.frames])

  // 鏡頭：一直在錄；這組結束就把這段送出去，馬上開始錄下一段
  function startRecorder() {
    const s = stream.current
    if (!s) return
    const type = ['video/webm;codecs=vp9', 'video/webm', 'video/mp4'].find((m) => MediaRecorder.isTypeSupported(m))
    const r = new MediaRecorder(s, type ? { mimeType: type } : undefined)
    chunks.current = []
    r.ondataavailable = (e) => e.data.size && chunks.current.push(e.data)
    r.onstop = () => {
      void flow.start(new Blob(chunks.current, { type: r.mimeType }), ex)
      pose.reset()
      startRecorder()
    }
    r.start(500)
    recorder.current = r
  }
  const endSet = () => recorder.current?.state === 'recording' && recorder.current.stop()

  const tNow = pose.latest?.t ?? 0
  const reps = an?.reps ?? []
  const lastRep = reps[reps.length - 1]
  const idle = lastRep ? tNow - lastRep.tEnd : 0
  const busy = flow.state.phase === 'uploading' || flow.state.phase === 'running'

  // 自動送後端：鏡頭＝做完最後一下 4 秒沒動作；範例影片＝播完一輪
  useEffect(() => {
    if (source === 'camera' && lastRep && idle > SET_IDLE_SEC && !busy) endSet()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idle > SET_IDLE_SEC])
  const loopEnd = useRef<() => void>(() => {})
  loopEnd.current = () => {
    if (source === 'camera' || sentOnce.current) return
    sentOnce.current = true
    void fetch(`/prototype-media/${source}.mp4`)
      .then((r) => r.blob())
      .then((b) => flow.start(b, ex))
  }

  const view = useMemo(() => (an ? viewAt(an, tNow) : null), [an, tNow])
  // 曲線只在重算（每 0.15 秒）時換資料；視窗每秒往前移一格，不要每幀重畫整條線
  const chartPts = useMemo(() => (an ? an.frames.map((f, i) => ({ t: f.t, v: an.angle[i] })) : []), [an])
  const chartBands = useMemo(() => reps.map((r) => ({ a: r.tStart, b: r.tEnd, n: r.n, tone: r.checks.some((c) => c.status === 'fix') ? ('fix' as const) : undefined })), [reps])
  const win0 = Math.max(0, Math.floor(tNow) - 20)
  const side = an?.side
  const [ja, jb, jc] = side ? cfg.joints(side) : [0, 0, 0]
  const p = pose.latest?.p ?? null
  const pts = p ? p.map((q) => (seen(q, 0.35) ? { x: q[0], y: q[1] } : null)) : null
  const markers = side
    ? [
        { n: 1, color: MARK_COLORS[0], idx: jb },
        { n: 2, color: MARK_COLORS[1], idx: side.sh },
        { n: 3, color: MARK_COLORS[2], idx: side.hip },
      ]
    : []

  const done = flow.state.phase === 'done' ? flow.state.sessionId : null
  const rep = useReport(done)
  const status: AdviceItem[] = (() => {
    const s = flow.state
    if (s.phase === 'uploading') return [{ key: 's', tone: 'info', tag: 'AI 教練', text: `收到這組，上傳中 ${Math.round(s.progress * 100)}%` }]
    if (s.phase === 'running') {
      const run = s.job?.stages.find((x) => x.state === 'running')
      return [{ key: 's', tone: 'info', tag: 'AI 教練查核中', text: run ? `${STAGE_ZH[run.id] ?? run.id}…` : '排隊中…' }]
    }
    if (s.phase === 'failed') return [{ key: 's', tone: 'fix', tag: 'AI 教練沒回來', text: s.message }]
    return []
  })()
  const verified = reportAdvice(rep.report)
  const local: AdviceItem[] = (view?.advice ?? []).slice(0, 3).map((a) => ({ key: `r${a.rep}`, tone: a.tone, tag: `第 ${a.rep} 下`, text: a.text }))
  const hint =
    source === 'camera'
      ? lastRep && !busy
        ? `停 ${Math.max(0, Math.ceil(SET_IDLE_SEC - idle))} 秒自動結束這組`
        : '開始做，系統會自動數'
      : '播完一輪＝這組做完，自動交給 AI 教練'

  return (
    <>
      <main className="relative min-w-0 flex-1">
        <Stage videoRef={setVideoEl} pts={pts} bones={MP_BONES} highlight={side ? [[ja, jb], [jb, jc]] : []} markers={markers} mirror={source === 'camera'} className="absolute inset-0" />
        <div className="absolute left-4 top-4 flex items-center gap-2">
          <Link to="/proto/live" className="flex items-center gap-1 rounded-md bg-black/60 py-1 pl-1 pr-2 text-sm backdrop-blur hover:bg-black/80">
            <ChevronLeft className="size-4" /> {cfg.zh}
          </Link>
          <span className="flex items-center gap-1.5 rounded-md bg-red-600 px-2 py-1 text-xs font-bold tracking-wider">
            <span className="size-2 animate-pulse rounded-full bg-white" /> LIVE
          </span>
          <div className="inline-flex rounded-lg bg-black/60 p-0.5 text-xs backdrop-blur">
            {SOURCES.map(([id, label]) => (
              <button key={id} type="button" onClick={() => setSource(id)} className={`rounded-md px-2.5 py-1 ${id === source ? 'bg-white text-black' : 'text-white/70'}`}>
                {label}
              </button>
            ))}
          </div>
          <button type="button" onClick={() => setGear(!gear)} className="grid size-7 place-items-center rounded-md bg-black/60 backdrop-blur" title="骨架模型">
            <Settings2 className="size-4" />
          </button>
        </div>
        {gear && (
          <div className="absolute left-4 top-14 rounded-lg bg-black/80 p-3 text-xs backdrop-blur">
            <div className="mb-1 text-white/60">骨架模型（MediaPipe）</div>
            <div className="mb-2 flex gap-1">
              {(['lite', 'full', 'heavy'] as const).map((s) => (
                <button key={s} type="button" onClick={() => setSize(s)} className={`rounded px-2 py-1 ${s === size ? 'bg-white text-black' : 'bg-white/10'}`}>
                  {s}
                </button>
              ))}
              <button type="button" onClick={() => setSmooth(!smooth)} className={`rounded px-2 py-1 ${smooth ? 'bg-white text-black' : 'bg-white/10'}`}>
                平滑
              </button>
            </div>
            <div className="font-cond text-white/70">
              {pose.delegate || '載入中'} · {pose.fps.toFixed(0)} fps · {pose.inferMs.toFixed(0)} ms/幀
            </div>
          </div>
        )}
        {/* 右上角：小人示範標準動作 */}
        <div className="absolute right-4 top-4 flex flex-col items-end gap-1">
          <Figure ex={ex} size={190} />
          <span className="rounded bg-black/60 px-2 py-0.5 text-[11px] text-white/80">標準動作</span>
        </div>
        {(camErr || pose.error) && <p className="absolute inset-x-4 top-28 rounded bg-red-900/80 p-2 text-sm">{camErr ? `開不了鏡頭：${camErr}` : `模型載入失敗：${pose.error}`}</p>}
        <div className="absolute bottom-6 left-4 flex items-center gap-3">
          {source === 'camera' ? (
            <button type="button" onClick={endSet} disabled={!lastRep || busy} className="flex items-center gap-2 rounded-full bg-white px-4 py-2 text-sm font-semibold text-black disabled:opacity-40">
              <Square className="size-4 fill-black" /> 結束這組
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                if (!videoEl) return
                if (videoEl.paused) void videoEl.play().then(() => setPlaying(true))
                else (videoEl.pause(), setPlaying(false))
              }}
              className="grid size-9 place-items-center rounded-full bg-white text-black"
            >
              {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
            </button>
          )}
          <span className="flex items-center gap-1.5 rounded-full bg-black/60 px-3 py-1.5 text-xs text-white/80 backdrop-blur">
            <Circle className={`size-2.5 ${source === 'camera' ? 'fill-red-500 text-red-500' : 'fill-sky-400 text-sky-400'}`} />
            {hint}
          </span>
        </div>
      </main>
      <Panel>
        <Header en={cfg.en} sub={`${cfg.zh} · 第 ${view?.current?.n ?? '—'} 下`} score={view?.setScore ?? '—'} scoreLabel="即時分數" />
        <AdviceBlock
          items={[...status, ...verified, ...(verified.length ? [] : local)]}
          empty="開始做第一下"
          right={verified.length ? (rep.broken ? '⚠ 報告格式有錯' : '後端已查核') : '每下一句'}
        />
        {done && (
          <Link to={`/proto/report/${done}`} className="mt-2 inline-block text-sm text-sky-300 hover:underline">
            看這組完整報告 →
          </Link>
        )}
        <RepTiles tiles={reps.map((r) => ({ n: r.n, value: r.score, segs: r.checks.map((c) => c.status), active: lastRep?.n === r.n }))} empty="還沒數到完整的一下" />
        <BigNumber value={view?.angle != null ? Math.round(view.angle) : '—'} label={cfg.angleLabel} state={view?.phase && view.phase !== '—' ? view.phase : p ? '找手臂中' : '找不到人'} />
        <Phases names={cfg.phases} active={view?.phase ?? ''} />
        {an && (
          <section className="mt-4">
            <Chart points={chartPts} bands={chartBands} t={tNow} t0={win0} t1={win0 + 21} height={110} />
          </section>
        )}
        <Details title="細節">
          {lastRep && (
            <NumberGrid
              title={`第 ${lastRep.n} 下`}
              items={[
                ['幅度', `${Math.round(lastRep.minA)}°→${Math.round(lastRep.maxA)}°`],
                [cfg.eccFirst ? '下蹲' : '舉起', `${lastRep.conSec.toFixed(1)} s`],
                [cfg.eccFirst ? '起身' : '下放', `${lastRep.eccSec.toFixed(1)} s`],
                ['上臂晃動', fmt(lastRep.swing)],
              ]}
            />
          )}
          <LiveList
            items={[
              { n: 1, color: MARK_COLORS[0], label: cfg.angleLabel, value: fmt(view?.angle) },
              { n: 2, color: MARK_COLORS[1], label: '上臂晃動', value: fmt(view?.swing) },
              { n: 3, color: MARK_COLORS[2], label: '軀幹傾角', value: view?.lean == null ? '看不到' : fmt(view.lean) },
            ]}
          />
          {view?.current && <CheckList title={`第 ${view.current.n} 下檢查`} right="前端規則" items={view.current.checks.map((c) => ({ key: c.id, label: c.label, rule: c.rule, value: c.value, status: c.status }))} />}
        </Details>
      </Panel>
    </>
  )
}
