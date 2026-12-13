/** PROTOTYPE：報告頁（版本 A 版面）＋真後端資料：影片、骨架序列、決策模型與 LLM 的報告、查核結果、每一步耗時。 */
import { Pause, Play } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router'
import { useAnalysisData, type AnalysisData } from '@/features/report/useAnalysisData'
import { currentSource } from '@/lib/api/source'
import { ANGLE_ZH, CROSS_ZH, METRIC_ZH, PHASE_ZH, REJECT_ZH, STAGE_ZH, UNIT_TEXT, mediaUrl } from './api'
import {
  AdviceBlock,
  BigNumber,
  COCO_BONES,
  Chart,
  CheckList,
  Details,
  Header,
  LiveList,
  MARK_COLORS,
  NumberGrid,
  Panel,
  Phases,
  RepTiles,
  Stage,
  Title,
  type Status,
} from './hud'
import { Figure } from './figure'
import { reportAdvice } from './report-data'

const MARK_N: Record<string, number> = { '①': 1, '②': 2, '③': 3, '④': 4, '⑤': 5 }
const OUTCOME: Record<string, Status> = { ok: 'ok', fix: 'fix', undecidable: 'unknown' }
const unitText = (u: string) => UNIT_TEXT[u] ?? ''
const angleName = (m: { key: string; label: string | null }) => ANGLE_ZH[m.key] ?? m.label ?? m.key
const num = (v: number | null | undefined, u = '', d = 0) => (v == null ? '—' : `${v.toFixed(d)}${u}`)

export default function ReportPage() {
  const { sessionId = '' } = useParams()
  const st = useAnalysisData(sessionId)
  if (st.status === 'loading') return <div className="grid flex-1 place-items-center text-white/60">讀取報告中…</div>
  if (st.status === 'error') return <div className="grid flex-1 place-items-center text-red-300">讀不到報告：{st.message}</div>
  return <Report key={sessionId} data={st.data} />
}

function Report({ data }: { data: AnalysisData }) {
  const { session, series } = data
  const [raw, setRaw] = useState<AnalysisData['report']>(null)
  useEffect(() => {
    if (data.report || data.reportState !== 'error') return
    const src = currentSource()
    void fetch(`${src.base()}/api/sessions/${encodeURIComponent(session.session_id)}/report`, { headers: src.headers() })
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => j && setRaw(j))
  }, [data, session.session_id])
  const report = data.report ?? raw
  const broken = !data.report && !!raw
  const video = useRef<HTMLVideoElement | null>(null)
  const [t, setT] = useState(0)
  const [playing, setPlaying] = useState(false)
  useEffect(() => {
    let raf = 0
    const tick = () => {
      if (video.current) setT(video.current.currentTime)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [])
  useEffect(() => {
    const v = video.current
    if (!v || !session.media.video_url) return
    v.src = mediaUrl(session.media.video_url)
    const first = session.reps.find((r) => r.counted)
    v.onloadedmetadata = () => {
      if (first) v.currentTime = Math.max(0, first.t_start - 0.3)
    }
  }, [session])
  const seek = (s: number) => {
    if (video.current) video.current.currentTime = s
  }
  const toggle = () => {
    const v = video.current
    if (!v) return
    if (v.paused) void v.play().then(() => setPlaying(true))
    else {
      v.pause()
      setPlaying(false)
    }
  }

  const side = series?.reps[0]?.side ?? session.reps[0]?.side ?? 'left'
  const metas = useMemo(() => {
    const all = series?.angle_meta ?? []
    const bySym = new Map<string, (typeof all)[number]>()
    for (const m of all) {
      const sym = m.marker ?? ''
      const cur = bySym.get(sym)
      if (!cur || (m.side === side && cur.side !== side)) bySym.set(sym, m)
    }
    return [...bySym.values()].filter((m) => m.marker && MARK_N[m.marker])
  }, [series, side])
  const primary = metas[0]

  // 游標那一幀
  const frame = useMemo(() => {
    const fs = series?.frames ?? []
    if (!fs.length) return null
    let lo = 0
    let hi = fs.length - 1
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1
      if (fs[mid].t_sec <= t) lo = mid
      else hi = mid - 1
    }
    return fs[lo]
  }, [series, t])
  const pts = frame ? frame.kp.map((p, i) => (p[2] >= 0.3 && frame.in_frame?.[i] !== false && p[0] >= 0 && p[0] <= 1 && p[1] >= 0 && p[1] <= 1 ? { x: p[1], y: p[0] } : null)) : null
  const names: string[] = series?.keypoint_names ?? []
  const markers = metas.map((m, i) => ({ n: MARK_N[m.marker!], color: MARK_COLORS[i % MARK_COLORS.length], idx: m.anchor ? names.indexOf(m.anchor) : -1 })).filter((m) => m.idx >= 0)
  const armIdx = side === 'left' ? [5, 7, 9] : [6, 8, 10]

  const counted = session.reps.filter((r) => r.counted)
  const curRep = session.reps.find((r) => r.t_start <= t && t <= r.t_end) ?? [...session.reps].reverse().find((r) => r.t_end < t) ?? counted[0]
  const repChecks = report?.reps.find((r) => r.rep === curRep?.rep)
  const allChecks = report?.reps.flatMap((r) => r.checks) ?? []
  const judged = allChecks.filter((c) => c.outcome !== 'undecidable')
  const passRate = judged.length ? Math.round((100 * judged.filter((c) => c.outcome === 'ok').length) / judged.length) : null
  const judgeModel = allChecks.find((c) => c.model)?.model?.model

  // AI 教練：要改的、小提醒放最前面（同一份整理邏輯，即時頁也用）
  const items = reportAdvice(report)

  const PREFER = ['rom_deg', 'tempo_concentric_sec', 'tempo_eccentric_sec', 'peak_velocity_deg_s']
  const metaPick = PREFER.map((k) => session.metrics_meta.find((m) => m.key === k)).filter((m): m is (typeof session.metrics_meta)[number] => !!m)
  const metrics = (metaPick.length ? metaPick : session.metrics_meta.slice(0, 4)).map((m): [string, string] => [METRIC_ZH[m.key] ?? m.label ?? m.key, num(curRep?.metrics?.[m.key] as number | null | undefined, unitText(m.unit), m.unit === 'deg' ? 0 : 1)])
  const stages = (report?.trace.stages ?? []).filter((s) => s.ms != null && s.ms > 0)
  const maxMs = Math.max(1, ...stages.map((s) => s.ms ?? 0))

  return (
    <>
      <main className="relative min-w-0 flex-1">
        <Stage videoRef={video} pts={pts} bones={COCO_BONES} highlight={[[armIdx[0], armIdx[1]], [armIdx[1], armIdx[2]]]} markers={markers} className="absolute inset-0" />
        <div className="absolute left-4 top-4 flex items-center gap-2">
          <span className="rounded-md bg-sky-500 px-2 py-1 text-xs font-bold tracking-wider text-black">REPLAY</span>
          <span className="rounded-md bg-black/60 px-2 py-1 text-xs text-white/80 backdrop-blur">真後端分析結果</span>
        </div>
        <div className="absolute right-4 top-4 flex flex-col items-end gap-1">
          <Figure ex={session.exercise} size={190} />
          <span className="rounded bg-black/60 px-2 py-0.5 text-[11px] text-white/80">標準動作</span>
        </div>
        {!session.media.video_url && <p className="absolute inset-x-4 top-16 rounded bg-black/70 p-3 text-sm">影片已過 24 小時被清掉，只剩報告。</p>}
        <div className="absolute bottom-6 left-4 flex items-center gap-3 rounded-full bg-black/60 px-3 py-1.5 backdrop-blur">
          <button type="button" onClick={toggle} className="grid size-7 place-items-center rounded-full bg-white text-black">
            {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
          </button>
          <span className="font-cond text-sm tabular-nums text-white/80">
            {t.toFixed(1)} / {session.summary.duration_sec.toFixed(1)} s
          </span>
        </div>
      </main>
      <Panel>
        <Header
          en={(data.exerciseName?.en ?? session.exercise).replace(/^Dumbbell /, '')}
          sub={`${data.exerciseName?.zh ?? session.exercise} · 計入 ${session.summary.reps_counted} 下${session.summary.reps_rejected ? `、沒算 ${session.summary.reps_rejected} 下` : ''}`}
          score={passRate ?? '—'}
          scoreUnit="%"
          scoreLabel="檢查通過率"
        />
        {broken && (
          <p className="mt-3 rounded-md border border-red-400/60 bg-red-950/60 p-2 text-xs leading-snug text-red-200">
            這份報告沒通過合約檢查（後端 bug：有句子被標「已查核」，但它引用的檢查是「不能講」）。正式前端會整份不顯示，原型照樣顯示給你看。
          </p>
        )}
        <AdviceBlock items={items} empty={data.reportState === 'missing' ? '報告還沒好' : '讀報告中…'} right={report?.meta.model ? `LLM ${report.meta.model}` : ''} />
        <Phases names={['舉起', '頂點', '下放', '底部']} active={frame?.phase ? PHASE_ZH[frame.phase] : ''} />
        <RepTiles
          tiles={session.reps.map((r) => {
            const rc = report?.reps.find((x) => x.rep === r.rep)
            return {
              n: r.rep,
              value: !r.counted ? '×' : rc ? (rc.status === 'ok' ? 'OK' : rc.status === 'fix' ? `${rc.n_issues}` : '?') : '–',
              segs: rc ? rc.checks.map((c) => OUTCOME[c.outcome]) : ['waiting'],
              active: curRep?.rep === r.rep,
              dim: !r.counted,
              note: !r.counted ? `沒算：${REJECT_ZH[r.reject_reason ?? ''] ?? r.reject_reason}` : rc?.status === 'fix' ? `${rc.n_issues} 項要改` : undefined,
              onClick: () => seek(r.t_start),
            }
          })}
        />
        {primary && series && (
          <section className="mt-4">
            <Title right={`${t.toFixed(1)} / ${series.duration_sec.toFixed(0)} s`}>{angleName(primary)}</Title>
            <Chart
              points={series.frames.map((f) => ({ t: f.t_sec, v: f.angles[primary.key] ?? null }))}
              bands={counted.map((r) => ({ a: r.t_start, b: r.t_end, n: r.rep, tone: report?.reps.find((x) => x.rep === r.rep)?.status === 'fix' ? 'fix' : undefined }))}
              t={t}
              t1={series.duration_sec}
              onSeek={seek}
            />
          </section>
        )}
        <BigNumber value={primary && frame?.angles[primary.key] != null ? Math.round(frame.angles[primary.key]!) : '—'} label={`${primary ? angleName(primary) : '角度'} · 游標`} state={frame?.phase ? `${PHASE_ZH[frame.phase]}中` : '—'} />
        <Details title="細節：數字、檢查、用了哪些模型">
        {curRep && <NumberGrid title={`第 ${curRep.rep} 下數字`} items={metrics} />}
        <LiveList
          right="游標這一幀"
          items={metas.map((m, i) => ({ n: MARK_N[m.marker!], color: MARK_COLORS[i % MARK_COLORS.length], label: angleName(m), value: num(frame?.angles[m.key], m.unit === 'deg' ? '°' : '') }))}
        />
        {repChecks && (
          <CheckList
            title={`第 ${repChecks.rep} 下檢查`}
            right="規則＋決策模型"
            items={repChecks.checks.map((c) => ({
              key: c.check_id,
              label: c.label,
              rule: `${c.rule.op} ${c.rule.threshold}${unitText(c.rule.unit)}${c.rule.value_status === 'proposed' ? '（暫定）' : ''}`,
              value: num(c.rule.value, unitText(c.rule.unit), c.rule.unit === 'deg' ? 0 : 2),
              status: OUTCOME[c.outcome],
              note: [CROSS_ZH[c.cross_check.status], c.model ? `模型選「${c.model.choice}」` : null].filter(Boolean).join(' · '),
            }))}
          />
        )}
        <section className="mt-4">
          <Title right={report ? `共 ${(report.trace.total_ms / 1000).toFixed(1)} s` : ''}>這次用到的模型與耗時</Title>
          <ul className="mb-3 grid grid-cols-2 gap-x-3 gap-y-1 text-[13px]">
            <li className="text-white/60">骨架</li>
            <li className="truncate text-right">{session.model.pose}</li>
            <li className="text-white/60">決策模型（看關鍵幀）</li>
            <li className="truncate text-right">{judgeModel ?? '沒有'}</li>
            <li className="text-white/60">LLM（寫報告）</li>
            <li className="truncate text-right">{report?.meta.model ?? '備援句'}</li>
            <li className="text-white/60">查核</li>
            <li className="text-right">規則式（{report?.meta.verified_by ?? '—'}）</li>
          </ul>
          <ul className="flex flex-col gap-1">
            {stages.map((s) => (
              <li key={s.id} className="flex items-center gap-2 text-[12px]">
                <span className="w-32 shrink-0 truncate text-white/70">{STAGE_ZH[s.id] ?? s.name.zh ?? s.id}</span>
                <span className="h-2 rounded-sm bg-sky-400/80" style={{ width: `${Math.max(2, ((s.ms ?? 0) / maxMs) * 170)}px` }} />
                <span className="font-cond text-white/60 tabular-nums">{((s.ms ?? 0) / 1000).toFixed(1)} s</span>
              </li>
            ))}
          </ul>
        </section>
        </Details>
      </Panel>
    </>
  )
}
