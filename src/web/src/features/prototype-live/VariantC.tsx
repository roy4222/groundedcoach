/** PROTOTYPE 版本 C「專注鏡子」：影片滿版，資訊直接疊在畫面上；字大，攤位三公尺外看得到。沒有側欄。 */
import { Menu, Pause, Play, ShieldCheck } from 'lucide-react'
import { Stage } from './Stage'
import { MARKERS, liveText } from './engine'
import type { VariantProps } from './LivePrototype'

function Ring({ value }: { value: number | null }) {
  const r = 44
  const c = 2 * Math.PI * r
  const v = value ?? 0
  const color = v >= 85 ? '#a3e635' : v >= 70 ? '#facc15' : '#fb923c'
  return (
    <div className="relative size-28">
      <svg viewBox="0 0 100 100" className="size-full -rotate-90">
        <circle cx={50} cy={50} r={r} fill="rgba(0,0,0,.45)" stroke="rgba(255,255,255,.15)" strokeWidth={8} />
        <circle cx={50} cy={50} r={r} fill="none" stroke={color} strokeWidth={8} strokeLinecap="round" strokeDasharray={`${(v / 100) * c} ${c}`} />
      </svg>
      <div className="absolute inset-0 grid place-items-center text-center">
        <div>
          <div className="font-cond text-4xl font-bold leading-none tabular-nums">{value ?? '—'}</div>
          <div className="text-[11px] text-white/70">本組分數</div>
        </div>
      </div>
    </div>
  )
}

export default function VariantC({ an, live, player, source, sourcePicker, nav }: VariantProps) {
  const reps = an?.reps ?? []
  const done = live?.done.length ?? 0
  const latest = live?.advice[0]
  return (
    <div className="relative h-dvh w-full overflow-hidden bg-black text-white">
      <Stage videoRef={player.ref} an={an} live={live} source={source} fit={source === 'classmate' ? 'contain' : 'cover'} boneColor="#ffffff" className="absolute inset-0" />

      {/* 上方：動作名＋來源＋分數圈 */}
      <div className="absolute inset-x-0 top-0 flex items-start justify-between bg-gradient-to-b from-black/80 to-transparent p-6 pb-16">
        <div className="flex items-start gap-4">
          <button type="button" onClick={() => nav('選單')} className="grid size-11 place-items-center rounded-full bg-white/10 backdrop-blur hover:bg-white/20" title="選單（頁面還在討論）">
            <Menu className="size-5" />
          </button>
          <div>
            <div className="flex items-center gap-2 text-sm text-white/70">
              <span className="size-2 animate-pulse rounded-full bg-red-500" /> 即時 · 模擬數據
            </div>
            <h1 className="mt-0.5 text-3xl font-bold">啞鈴彎舉</h1>
            <div className="mt-2">{sourcePicker('dark')}</div>
          </div>
        </div>
        <Ring value={live?.setScore ?? null} />
      </div>

      {/* 左：大次數 */}
      <div className="absolute left-6 top-1/2 -translate-y-1/2 rounded-3xl bg-black/55 px-6 py-5 backdrop-blur">
        <div className="font-cond text-[160px] font-bold leading-[0.8] tabular-nums drop-shadow-[0_4px_20px_rgba(0,0,0,.6)]">{done}</div>
        <div className="font-cond mt-2 text-3xl text-white/80">/ {reps.length || '—'} 下</div>
        <div className="mt-4 inline-block rounded-full bg-sky-400 px-4 py-1 text-xl font-bold text-[#0b2a4a]">{live?.phase === '—' ? '找手臂中' : live?.phase}</div>
      </div>

      {/* 右：即時數值 */}
      <ul className="absolute right-6 top-1/2 flex -translate-y-1/2 flex-col gap-2">
        {MARKERS.map((m) => {
          const v = liveText(live, m.n)
          return (
            <li key={m.n} className="flex min-w-48 items-center gap-3 rounded-2xl bg-black/50 px-4 py-2 backdrop-blur">
              <span className="font-cond grid size-7 place-items-center rounded-full font-bold text-black" style={{ background: m.color }}>
                {m.n}
              </span>
              <span className="flex-1 text-sm text-white/80">{m.label}</span>
              <span className="font-cond text-3xl font-bold tabular-nums" style={{ color: m.color }}>
                {v}
              </span>
            </li>
          )
        })}
      </ul>

      {/* 下：AI 一句話＋每下的點 */}
      <div className="absolute inset-x-0 bottom-0 flex flex-col items-center gap-4 bg-gradient-to-t from-black/85 to-transparent px-6 pb-20 pt-24">
        {latest ? (
          <div className={`max-w-3xl rounded-2xl border-l-8 bg-black/60 px-6 py-4 backdrop-blur ${latest.tone === 'fix' ? 'border-orange-400' : 'border-lime-400'}`}>
            <div className="mb-1 flex items-center gap-2 text-sm text-white/70">
              <span className="font-semibold text-white">第 {latest.rep} 下</span>
              <span className="inline-flex items-center gap-1 text-sky-300">
                <ShieldCheck className="size-4" /> 已查核
              </span>
              <span>· {latest.basis}</span>
            </div>
            <p className="text-3xl font-semibold leading-snug">{latest.text}</p>
          </div>
        ) : (
          <p className="text-2xl text-white/70">開始做第一下吧</p>
        )}
        <div className="flex items-center gap-2">
          {source !== 'camera' && (
            <button type="button" onClick={player.toggle} className="mr-2 grid size-9 place-items-center rounded-full bg-white text-black">
              {player.playing ? <Pause className="size-4" /> : <Play className="size-4" />}
            </button>
          )}
          {reps.map((r) => {
            const isDone = done >= r.n
            const isCur = live?.current?.n === r.n
            const bad = r.checks.some((c) => c.status === 'fix')
            return (
              <button
                key={r.n}
                type="button"
                onClick={() => player.seek(r.tStart)}
                title={`第 ${r.n} 下${isDone ? ` · ${r.score} 分` : ''}`}
                className={`font-cond grid size-10 place-items-center rounded-full text-lg font-bold ${isCur ? 'bg-white text-black ring-4 ring-sky-400' : isDone ? (bad ? 'bg-orange-400 text-black' : 'bg-lime-400 text-black') : 'bg-white/15 text-white/60'}`}
              >
                {isDone ? r.score : r.n}
              </button>
            )
          })}
        </div>
      </div>
      {player.camError && <p className="absolute inset-x-6 top-40 rounded bg-red-900/80 p-2 text-sm">開不了鏡頭：{player.camError}</p>}
    </div>
  )
}
