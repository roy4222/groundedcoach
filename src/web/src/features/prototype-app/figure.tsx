/** PROTOTYPE：3D 小人（沿用 ROY-653 的 ExercisePreview）與「先選動作」的卡片頁。 */
import { lazy, Suspense } from 'react'
import { useNavigate } from 'react-router'
import { EXERCISES, EX_IDS, type ExId } from './live-engine'
import { Page } from './hud'

const ExercisePreview = lazy(() => import('@/preview/ExercisePreview'))

/** 會做動作的 3D 小人；外面包一張淺色卡，深色頁面上也看得清楚。點一下放大。 */
export function Figure({ ex, size = 200, mode = 'demo', ruleId, className = '' }: { ex: string; size?: number; mode?: 'demo' | 'error'; ruleId?: string; className?: string }) {
  return (
    <div className={`overflow-hidden rounded-xl bg-[#f1f0ec] shadow-lg ${className}`} style={{ width: size, height: size }}>
      <Suspense fallback={<div className="grid size-full place-items-center text-xs text-black/40">3D 載入中…</div>}>
        <ExercisePreview exerciseId={ex} size={size} mode={mode} ruleId={ruleId} />
      </Suspense>
    </div>
  )
}

const VIEW_ICON: Record<ExId, string> = {
  bicep_curl: '側面／斜 45°',
  shoulder_press: '正面／側面',
  lateral_raise: '正面',
  goblet_squat: '側面／斜 45°',
  bent_over_row: '側面',
}

/** 先選動作：每張卡都有小人在做那個動作 */
export function ExercisePicker({ title, sub, to }: { title: string; sub: string; to: (ex: ExId) => string }) {
  const nav = useNavigate()
  return (
    <Page title={title} sub={sub}>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        {EX_IDS.map((id) => (
          <div
            key={id}
            role="button"
            tabIndex={0}
            onClick={() => nav(to(id))}
            onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && nav(to(id))}
            className="group flex cursor-pointer flex-col items-center gap-3 rounded-2xl border border-white/10 bg-[#22263a] p-4 text-left transition hover:-translate-y-1 hover:border-sky-400"
          >
            <Figure ex={id} size={180} className="pointer-events-none" />
            <div className="w-full">
              <div className="text-lg font-semibold">{EXERCISES[id].zh}</div>
              <div className="font-cond text-sm uppercase tracking-wide text-white/45">{EXERCISES[id].en}</div>
              <div className="mt-1 text-xs text-sky-300/80">📷 {VIEW_ICON[id]}</div>
            </div>
          </div>
        ))}
      </div>
    </Page>
  )
}
