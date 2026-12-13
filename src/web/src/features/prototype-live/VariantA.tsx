/** PROTOTYPE 版本 A「轉播 HUD」：照 Boss 的參考圖。左邊影片＋骨架，右邊深色半透明資料面板。 */
import { Activity, Dumbbell, History, LayoutDashboard, Pause, Play, Radio, Settings, ShieldCheck, Upload } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { AngleChart, Stage } from './Stage'
import { MARKERS, fmt, liveText, type CheckStatus } from './engine'
import type { VariantProps } from './LivePrototype'

const SQ: Record<CheckStatus, string> = { ok: 'bg-lime-400', fix: 'bg-orange-400', unknown: 'bg-slate-500', waiting: 'bg-slate-700' }
const SEG: Record<CheckStatus, string> = { ok: 'bg-lime-400', fix: 'bg-orange-400', unknown: 'bg-slate-500', waiting: 'bg-slate-600/60' }
const PHASES = ['舉起', '頂點', '下放', '底部'] as const

function Title({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div className="mb-2 flex items-end justify-between border-b border-white/10 pb-1">
      <h3 className="relative text-[15px] font-semibold tracking-wide text-white">
        {children}
        <span className="absolute -bottom-[5px] left-0 h-[3px] w-10 rounded bg-sky-400" />
      </h3>
      {right && <span className="font-cond text-sm text-white/60">{right}</span>}
    </div>
  )
}

export default function VariantA({ an, live, player, source, sourcePicker, nav }: VariantProps) {
  const reps = an?.reps ?? []
  const shown = live?.current ?? live?.done[live.done.length - 1] ?? null
  const latest = live?.advice[0]
  const strip = useRef<HTMLDivElement | null>(null)
  const curN = live?.current?.n ?? live?.done.length ?? 0
  useEffect(() => {
    const el = strip.current?.querySelector<HTMLElement>(`[data-rep="${curN}"]`)
    if (el && strip.current) strip.current.scrollTo({ left: el.offsetLeft - strip.current.offsetLeft - 140, behavior: 'smooth' })
  }, [curN])
  return (
    <div className="flex h-dvh w-full bg-black text-white">
      {/* 左側細導覽：頁面還在討論，先放圖示 */}
      <nav className="flex w-14 shrink-0 flex-col items-center gap-1 border-r border-white/10 bg-[#0d0f16] py-3">
        <div className="font-cond mb-3 grid size-9 place-items-center rounded-lg bg-sky-400 text-lg font-bold text-black">GC</div>
        {[
          [LayoutDashboard, '總覽'],
          [Radio, '即時訓練'],
          [Upload, '上傳分析'],
          [History, '紀錄'],
          [Dumbbell, '動作庫'],
        ].map(([Icon, label], i) => {
          const I = Icon as typeof Radio
          return (
            <button
              key={label as string}
              type="button"
              title={label as string}
              onClick={() => nav(label as string)}
              className={`grid size-10 place-items-center rounded-lg ${i === 1 ? 'bg-white/10 text-sky-300' : 'text-white/50 hover:bg-white/5 hover:text-white'}`}
            >
              <I className="size-5" />
            </button>
          )
        })}
        <div className="flex-1" />
        <button type="button" title="設定" onClick={() => nav('設定')} className="grid size-10 place-items-center rounded-lg text-white/50 hover:bg-white/5">
          <Settings className="size-5" />
        </button>
      </nav>

      {/* 影片 */}
      <main className="relative min-w-0 flex-1">
        <Stage videoRef={player.ref} an={an} live={live} source={source} fit="contain" className="absolute inset-0" />
        <div className="absolute left-4 top-4 flex items-center gap-2">
          <span className="flex items-center gap-1.5 rounded-md bg-red-600 px-2 py-1 text-xs font-bold tracking-wider">
            <span className="size-2 animate-pulse rounded-full bg-white" /> LIVE
          </span>
          <span className="rounded-md bg-black/60 px-2 py-1 text-xs text-white/80 backdrop-blur">模擬數據</span>
          {sourcePicker('dark')}
        </div>
        {source !== 'camera' && (
          <div className="absolute bottom-20 left-4 flex items-center gap-3 rounded-full bg-black/60 px-3 py-1.5 backdrop-blur">
            <button type="button" onClick={player.toggle} className="grid size-7 place-items-center rounded-full bg-white text-black">
              {player.playing ? <Pause className="size-4" /> : <Play className="size-4" />}
            </button>
            <span className="font-cond text-sm tabular-nums text-white/80">
              {player.t.toFixed(1)} / {an ? an.duration.toFixed(1) : '—'} s
            </span>
          </div>
        )}
        {player.camError && <p className="absolute inset-x-4 top-16 rounded bg-red-900/80 p-2 text-sm">開不了鏡頭：{player.camError}</p>}
      </main>

      {/* 右側資料面板 */}
      <aside className="w-[440px] shrink-0 overflow-y-auto bg-[#22263a]/95 px-5 pb-24 pt-4 backdrop-blur">
        <header className="flex items-start justify-between">
          <div>
            <h1 className="font-cond text-[42px] font-bold uppercase leading-none tracking-wide">Biceps Curl</h1>
            <p className="mt-1 text-[15px] text-white/70">
              啞鈴彎舉 · {source === 'side' ? '側面' : '正面近拍'} · 第 {live && live.repIndex >= 0 ? live.repIndex + 1 : '—'} / {reps.length || '—'} 下
            </p>
          </div>
          <div className="text-right">
            <span className="font-cond text-[56px] font-bold leading-none tabular-nums">{live?.setScore ?? '—'}</span>
            <span className="font-cond text-lg text-sky-400">/100</span>
          </div>
        </header>

        <section className="mt-4">
          <Title right={<span className="inline-flex items-center gap-1"><Activity className="size-3.5" /> 每下做完給一句</span>}>AI 教練</Title>
          {latest ? (
            <div className={`rounded-md border-l-4 bg-black/25 p-3 ${latest.tone === 'fix' ? 'border-orange-400' : 'border-lime-400'}`}>
              <div className="mb-1 flex items-center gap-2 text-xs">
                <span className={`rounded px-1.5 py-0.5 font-semibold text-black ${latest.tone === 'fix' ? 'bg-orange-400' : 'bg-lime-400'}`}>
                  第 {latest.rep} 下 · {latest.tone === 'fix' ? '要改' : '很好'}
                </span>
                <span className="inline-flex items-center gap-1 text-sky-300">
                  <ShieldCheck className="size-3.5" /> 已查核
                </span>
              </div>
              <p className="text-[17px] leading-snug">{latest.text}</p>
              <p className="mt-1 text-xs text-white/50">{latest.basis}</p>
            </div>
          ) : (
            <p className="text-sm text-white/50">做完第一下就會出現建議。</p>
          )}
          <ul className="mt-2 flex flex-col gap-1">
            {live?.advice.slice(1, 3).map((a) => (
              <li key={a.rep} className="flex gap-2 text-[13px] text-white/60">
                <span className="font-cond w-10 shrink-0 text-white/40">#{a.rep}</span>
                {a.text}
              </li>
            ))}
          </ul>
        </section>

        <div className="mt-4 grid grid-cols-4 gap-1">
          {PHASES.map((p) => (
            <span
              key={p}
              className={`rounded py-1.5 text-center text-[15px] font-semibold ${live?.phase === p ? 'bg-sky-400 text-[#0b2a4a]' : 'bg-white/10 text-white/80'}`}
            >
              {p}
            </span>
          ))}
        </div>

        <div ref={strip} className="mt-3 flex gap-2 overflow-x-auto pb-1">
          {reps.map((r) => {
            const isCur = live?.current?.n === r.n
            const isDone = (live?.done.length ?? 0) >= r.n
            const checks = isCur ? live!.current!.checks : r.checks
            return (
              <button
                key={r.n}
                data-rep={r.n}
                type="button"
                onClick={() => player.seek(r.tStart)}
                className={`w-[128px] shrink-0 rounded-md border bg-black/25 px-2.5 pb-2 pt-1.5 text-left ${isCur ? 'border-sky-400' : 'border-white/15'}`}
              >
                <div className="flex items-start justify-between">
                  <span className="text-xs text-white/60">第 {r.n} 下</span>
                  <span className="font-cond text-[34px] font-bold leading-none tabular-nums">{isDone ? r.score : '–'}</span>
                </div>
                <div className="mt-1.5 flex gap-0.5">
                  {checks.map((c) => (
                    <span key={c.id} className={`h-1.5 flex-1 rounded-sm ${isDone || isCur ? SEG[c.status] : 'bg-slate-600/60'}`} />
                  ))}
                </div>
              </button>
            )
          })}
          {!reps.length && <p className="text-sm text-white/50">讀取中…</p>}
        </div>

        <section className="mt-4">
          <Title right={`${player.t.toFixed(1)} / ${an ? an.duration.toFixed(0) : '—'} s`}>手肘角度</Title>
          {an && <AngleChart an={an} t={player.t} onSeek={player.seek} height={130} />}
        </section>

        <section className="mt-3 flex items-end gap-3">
          <span className="font-cond text-[88px] font-bold leading-[0.85] tabular-nums">{live?.elbow != null ? Math.round(live.elbow) : '—'}</span>
          <span className="font-cond pb-1 text-2xl text-white/80">°</span>
          <div className="pb-2 text-[15px]">
            <div className="text-white/70">手肘角度 · 現在</div>
            <div className="font-semibold text-sky-400">{live?.phase === '—' ? '找不到手臂' : `${live?.phase ?? ''}中`}</div>
          </div>
        </section>

        {shown && (
          <section className="mt-4">
            <Title>第 {shown.n} 下數字</Title>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
              {[
                ['幅度', `${Math.round(shown.minAngle)}°→${Math.round(shown.maxAngle)}°`],
                ['舉起時間', `${shown.conSec.toFixed(1)} s`],
                ['下放時間', live?.current?.n === shown.n ? '…' : `${shown.eccSec.toFixed(1)} s`],
                ['上臂晃動', fmt(shown.swing, '°')],
              ].map(([k, v]) => (
                <div key={k}>
                  <dt className="text-[13px] text-white/60">{k}</dt>
                  <dd className="font-cond text-[30px] font-bold leading-tight tabular-nums">{v}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}

        <section className="mt-4">
          <Title right="現在">即時</Title>
          <ul className="flex flex-col gap-1.5">
            {MARKERS.map((m) => (
              <li key={m.n} className="flex items-center gap-2.5">
                <span className="font-cond grid size-6 place-items-center rounded-full text-sm font-bold text-black" style={{ background: m.color }}>
                  {m.n}
                </span>
                <span className="flex-1 text-[15px]">{m.label}</span>
                <span className="font-cond text-[26px] font-bold leading-none tabular-nums" style={{ color: m.color }}>
                  {liveText(live, m.n)}
                </span>
              </li>
            ))}
          </ul>
        </section>

        {shown && (
          <section className="mt-4">
            <Title right={live?.current?.n === shown.n ? '進行中' : '已評分'}>第 {shown.n} 下檢查</Title>
            <ul className="flex flex-col gap-1">
              {(live?.current?.n === shown.n ? live.current.checks : shown.checks).map((c) => (
                <li key={c.id} className="flex items-center gap-2.5 text-[15px]">
                  <span className={`size-3 rounded-sm ${SQ[c.status]}`} />
                  <span className={`flex-1 ${c.status === 'waiting' ? 'text-white/50' : ''}`}>{c.label}</span>
                  <span className="text-xs text-white/40">{c.rule}</span>
                  <span
                    className={`font-cond w-16 text-right text-lg tabular-nums ${c.status === 'fix' ? 'text-orange-300' : c.status === 'ok' ? 'text-lime-300' : 'text-white/50'}`}
                  >
                    {c.status === 'waiting' ? '等待' : c.value}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

      </aside>
    </div>
  )
}
