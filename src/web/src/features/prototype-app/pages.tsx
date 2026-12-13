/** PROTOTYPE：其他頁（總覽、上傳、紀錄、動作庫、設定）。每頁都有 3D 小人；字少、圖多；資料打真後端。 */
import { ArrowRight, CheckCircle2, ChevronLeft, Circle, Loader2, Radio, Upload, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { useGet } from '@/lib/api/useGet'
import { PROTO_USER, STAGE_ZH, useAnalyzeFlow } from './api'
import { Figure } from './figure'
import { Page, Tile } from './hud'
import { EXERCISES, EX_IDS, type ExId } from './live-engine'

type Lbl = string | { en?: string; zh?: string } | null | undefined
const zh = (l: Lbl) => (typeof l === 'string' ? l : (l?.zh ?? l?.en ?? ''))
type Exercise = { id: string; name: { en: string; zh?: string }; status: string; camera: { views: string[]; tips: { en: string; zh?: string } } | null; common_errors: { rule_id: string; label: Lbl }[] }
type Catalog = { exercises: Exercise[] }
type HistoryRow = { session_id: string; created_at: string; workout_date: string; exercise: string; set_index: number; reps_counted: number; top_errors: string[]; report_available: boolean }
type History = { sessions: HistoryRow[] }
const VIEW_ZH: Record<string, string> = { side: '側面', '34': '斜 45°', front: '正面' }
const exName = (id: string) => EXERCISES[id as ExId]?.zh ?? id

function useCatalog() {
  const { data } = useGet<Catalog>('/api/exercises')
  const errLabel = (id: string) => {
    for (const e of data?.exercises ?? []) {
      const hit = e.common_errors.find((c) => c.rule_id === id)
      if (hit) return zh(hit.label) || id
    }
    return id.replace(/_/g, ' ')
  }
  return { list: data?.exercises ?? [], errLabel }
}

function useHistory() {
  return useGet<History>('/api/users/{user_id}/sessions', { user_id: PROTO_USER })
}

function SetRow({ s, errLabel, onHover }: { s: HistoryRow; errLabel: (id: string) => string; onHover?: () => void }) {
  return (
    <Link
      to={`/proto/report/${s.session_id}`}
      onMouseEnter={onHover}
      onFocus={onHover}
      className="flex items-center gap-4 rounded-lg border border-white/10 bg-[#22263a] px-4 py-3 hover:border-sky-400/60"
    >
      <div className="font-cond w-14 text-center">
        <div className="text-3xl font-bold leading-none">{s.reps_counted}</div>
        <div className="text-[11px] text-white/50">下</div>
      </div>
      <div className="min-w-0 flex-1">
        <div className="font-semibold">{exName(s.exercise)}</div>
        <div className="mt-1 flex flex-wrap gap-1.5">
          {s.top_errors.length ? (
            s.top_errors.map((e) => (
              <span key={e} className="rounded bg-orange-400/15 px-1.5 py-0.5 text-xs text-orange-300">
                {errLabel(e)}
              </span>
            ))
          ) : (
            <span className="rounded bg-lime-400/15 px-1.5 py-0.5 text-xs text-lime-300">沒有要改的</span>
          )}
        </div>
      </div>
      <div className="font-cond text-sm text-white/45">{new Date(s.created_at).toLocaleTimeString('zh-TW', { hour12: false, hour: '2-digit', minute: '2-digit' })}</div>
      <ArrowRight className="size-4 text-white/40" />
    </Link>
  )
}

export function OverviewPage() {
  const { data } = useHistory()
  const { errLabel } = useCatalog()
  const sets = data?.sessions ?? []
  const reps = sets.reduce((a, s) => a + s.reps_counted, 0)
  const top = Object.entries(sets.flatMap((s) => s.top_errors).reduce<Record<string, number>>((a, e) => ({ ...a, [e]: (a[e] ?? 0) + 1 }), {})).sort((a, b) => b[1] - a[1])[0]
  // 小人輪流示範 5 個動作
  const [i, setI] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setI((x) => (x + 1) % EX_IDS.length), 6000)
    return () => clearInterval(id)
  }, [])
  const ex = EX_IDS[i]
  return (
    <Page title="GroundedCoach" sub="有出處、會查核的 AI 健身教練">
      <section className="flex items-center gap-8 rounded-2xl border border-white/10 bg-gradient-to-br from-[#22263a] to-[#141724] p-6">
        <Figure key={ex} ex={ex} size={260} />
        <div className="flex-1">
          <div className="font-cond text-sm uppercase tracking-widest text-sky-300">{EXERCISES[ex].en}</div>
          <div className="mt-1 text-3xl font-bold">{EXERCISES[ex].zh}</div>
          <div className="mt-6 flex gap-3">
            <Link to="/proto/live" className="flex items-center gap-2 rounded-full bg-red-600 px-5 py-2.5 font-semibold">
              <Radio className="size-4" /> 即時訓練
            </Link>
            <Link to="/proto/upload" className="flex items-center gap-2 rounded-full bg-white px-5 py-2.5 font-semibold text-black">
              <Upload className="size-4" /> 上傳影片
            </Link>
          </div>
          <div className="mt-4 flex gap-1.5">
            {EX_IDS.map((id, k) => (
              <button key={id} type="button" onClick={() => setI(k)} className={`h-1.5 w-8 rounded-full ${k === i ? 'bg-sky-400' : 'bg-white/15'}`} aria-label={EXERCISES[id].zh} />
            ))}
          </div>
        </div>
      </section>
      <div className="mt-6 grid grid-cols-3 gap-4">
        <Tile label="組數" value={sets.length} accent />
        <Tile label="次數" value={reps} unit="下" />
        <Tile label="最常要改" value={<span className="text-[26px]">{top ? errLabel(top[0]) : '—'}</span>} note={top ? `${top[1]} 組` : undefined} />
      </div>
      <h2 className="mb-3 mt-8 text-lg font-semibold">最近</h2>
      <div className="flex flex-col gap-2">
        {sets.slice(0, 4).map((s) => (
          <SetRow key={s.session_id} s={s} errLabel={errLabel} />
        ))}
        {!sets.length && <p className="text-white/50">還沒有紀錄</p>}
      </div>
    </Page>
  )
}

export function UploadPage() {
  const { ex: exParam = 'bicep_curl' } = useParams()
  const ex = (EX_IDS.includes(exParam as ExId) ? exParam : 'bicep_curl') as ExId
  const [file, setFile] = useState<File | null>(null)
  const flow = useAnalyzeFlow()
  const nav = useNavigate()
  const s = flow.state
  useEffect(() => {
    if (s.phase === 'done') {
      const id = setTimeout(() => nav(`/proto/report/${s.sessionId}`), 900)
      return () => clearTimeout(id)
    }
  }, [s, nav])
  // 選好檔案就直接開始分析，不用再按一次
  const pick = (f: File | null) => {
    setFile(f)
    if (f) void flow.start(f, ex)
  }
  const stages = s.phase === 'running' || s.phase === 'done' || s.phase === 'failed' ? (s.job?.stages ?? []) : []
  return (
    <Page
      title="上傳影片"
      sub={EXERCISES[ex].zh}
      right={
        <Link to="/proto/upload" className="flex items-center gap-1 text-sm text-white/60 hover:text-white">
          <ChevronLeft className="size-4" /> 換動作
        </Link>
      }
    >
      <div className="grid gap-6 lg:grid-cols-[280px_1fr_320px]">
        <div className="flex flex-col items-center gap-2">
          <Figure ex={ex} size={280} />
          <span className="text-xs text-white/50">標準動作 · 📷 {EXERCISES[ex].view}</span>
        </div>
        <label className="flex cursor-pointer flex-col items-center justify-center gap-3 rounded-2xl border-2 border-dashed border-sky-400/50 bg-[#22263a] p-8 hover:bg-white/5">
          <Upload className="size-10 text-sky-400" />
          <span className="text-xl font-semibold">{file ? file.name : '選一支影片'}</span>
          <span className="text-sm text-white/45">選好就開始分析 · 60 秒內</span>
          <input type="file" accept="video/*" className="hidden" onChange={(e) => pick(e.target.files?.[0] ?? null)} />
        </label>
        <div className="rounded-2xl border border-white/10 bg-[#22263a] p-5">
          {s.phase === 'idle' && <p className="text-sm text-white/45">等你選影片</p>}
          {s.phase === 'uploading' && (
            <div className="mb-3">
              <div className="mb-1 text-sm">上傳 {Math.round(s.progress * 100)}%</div>
              <div className="h-2 rounded bg-white/10">
                <div className="h-2 rounded bg-sky-400" style={{ width: `${s.progress * 100}%` }} />
              </div>
            </div>
          )}
          <ul className="flex flex-col gap-1.5">
            {stages
              .filter((st) => st.state !== 'skipped')
              .map((st) => (
                <li key={st.id} className="flex items-center gap-2 text-sm">
                  {st.state === 'done' ? (
                    <CheckCircle2 className="size-4 text-lime-400" />
                  ) : st.state === 'running' ? (
                    <Loader2 className="size-4 animate-spin text-sky-400" />
                  ) : st.state === 'failed' ? (
                    <XCircle className="size-4 text-red-400" />
                  ) : (
                    <Circle className="size-4 text-white/25" />
                  )}
                  <span className="flex-1">{STAGE_ZH[st.id] ?? st.id}</span>
                  <span className="font-cond tabular-nums text-white/50">{st.ms != null ? `${(st.ms / 1000).toFixed(1)}s` : ''}</span>
                </li>
              ))}
          </ul>
          {s.phase === 'done' && <p className="mt-3 text-sm text-lime-300">好了，打開報告…</p>}
          {s.phase === 'failed' && <p className="mt-3 text-sm text-red-300">{s.message}</p>}
        </div>
      </div>
    </Page>
  )
}

export function HistoryPage() {
  const { data, loading, error } = useHistory()
  const { errLabel } = useCatalog()
  const rows = data?.sessions ?? []
  const [focus, setFocus] = useState<string | null>(null)
  const ex = focus ?? rows[0]?.exercise ?? 'bicep_curl'
  const days = new Map<string, HistoryRow[]>()
  for (const s of rows) days.set(s.workout_date, [...(days.get(s.workout_date) ?? []), s])
  return (
    <Page title="訓練紀錄" sub={`${rows.length} 組 · ${rows.reduce((a, r) => a + r.reps_counted, 0)} 下`}>
      <div className="grid gap-6 lg:grid-cols-[1fr_260px]">
        <div>
          {loading && <p className="text-white/50">讀取中…</p>}
          {error && <p className="text-red-300">{error.message}</p>}
          {[...days.entries()].map(([d, list]) => (
            <section key={d} className="mb-6">
              <h2 className="font-cond mb-2 text-2xl font-bold">{d}</h2>
              <div className="flex flex-col gap-2">
                {list.map((s) => (
                  <SetRow key={s.session_id} s={s} errLabel={errLabel} onHover={() => setFocus(s.exercise)} />
                ))}
              </div>
            </section>
          ))}
        </div>
        <div className="sticky top-6 flex flex-col items-center gap-2 self-start">
          <Figure key={ex} ex={ex} size={240} />
          <span className="text-sm text-white/60">{exName(ex)} · 標準動作</span>
        </div>
      </div>
    </Page>
  )
}

export function ExercisesPage() {
  const { list } = useCatalog()
  const byId = new Map(list.map((e) => [e.id, e]))
  return (
    <Page title="動作庫" sub="5 個動作 · 點小人可以放大、拖曳轉角度">
      <div className="grid gap-4 md:grid-cols-2">
        {EX_IDS.map((id) => {
          const e = byId.get(id)
          return (
            <article key={id} className="flex gap-4 rounded-2xl border border-white/10 bg-[#22263a] p-4">
              <Figure ex={id} size={170} />
              <div className="min-w-0 flex-1">
                <h2 className="text-xl font-bold">{EXERCISES[id].zh}</h2>
                <div className="font-cond text-sm uppercase tracking-wide text-white/45">{EXERCISES[id].en}</div>
                <div className="mt-2 text-sm text-sky-300">📷 {e?.camera?.views.map((v) => VIEW_ZH[v] ?? v).join('、') ?? EXERCISES[id].view}</div>
                <div className="mt-3 text-xs text-white/50">常見錯誤</div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {(e?.common_errors ?? []).map((c) => (
                    <span key={c.rule_id} className="rounded bg-orange-400/15 px-2 py-0.5 text-xs text-orange-300">
                      {zh(c.label) || c.rule_id}
                    </span>
                  ))}
                </div>
                <div className="mt-4 flex gap-2">
                  <Link to={`/proto/live/${id}`} className="rounded-full bg-red-600 px-3 py-1 text-xs font-semibold">
                    即時
                  </Link>
                  <Link to={`/proto/upload/${id}`} className="rounded-full bg-white px-3 py-1 text-xs font-semibold text-black">
                    上傳
                  </Link>
                </div>
              </div>
            </article>
          )
        })}
      </div>
    </Page>
  )
}

export function SettingsPage() {
  const health = useGet<Record<string, unknown>>('/api/health')
  return (
    <Page title="設定" sub="原型只放必要的">
      <div className="grid gap-4 lg:grid-cols-2">
        <Tile label="示範帳號" value={<span className="text-[28px]">{PROTO_USER}</span>} />
        <Tile label="後端" value={<span className={health.data ? 'text-lime-300' : 'text-red-300'}>{health.data ? '正常' : health.loading ? '…' : '連不上'}</span>} />
      </div>
    </Page>
  )
}
