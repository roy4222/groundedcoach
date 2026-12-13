/**
 * PROTOTYPE（丟棄用）：「即時訓練畫面長怎樣」的三個版本，掛在 /live，用 ?variant=A|B|C 切換、?source= 換影片。
 * 骨架是 MediaPipe 對影片事先算好的真資料；次數、分數、AI 建議是前端模擬。選定版本後重寫成正式頁，這些檔不進 main。
 */
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { PrototypeSwitcher } from '@/components/PrototypeSwitcher'
import { SOURCES, useAnalysis, useLive, usePlayer, type Analysis, type Live, type SourceId } from './engine'
import VariantA from './VariantA'
import VariantB from './VariantB'
import VariantC from './VariantC'
import './prototype.css'

export type VariantProps = {
  an: Analysis | null
  live: Live | null
  player: ReturnType<typeof usePlayer>
  source: SourceId
  sourcePicker: (theme: 'dark' | 'light') => React.ReactNode
  nav: (page: string) => void
}

const VARIANTS = [
  { key: 'A', name: '轉播 HUD', Component: VariantA },
  { key: 'B', name: 'shadcn Dashboard', Component: VariantB },
  { key: 'C', name: '專注鏡子', Component: VariantC },
]

export default function LivePrototype() {
  const [params, setParams] = useSearchParams()
  const variant = VARIANTS.find((v) => v.key === params.get('variant')) ?? VARIANTS[0]
  const source = (SOURCES.find((s) => s.id === params.get('source'))?.id ?? 'classmate') as SourceId
  const setSource = (s: SourceId) => {
    const p = new URLSearchParams(params)
    p.set('source', s)
    setParams(p, { replace: true })
  }
  const an = useAnalysis(source)
  const player = usePlayer(source, variant.key)
  const live = useLive(an, player.t)
  const [toast, setToast] = useState<string | null>(null)

  // 蓋住原本的頁首與導覽，畫面全部給原型
  useEffect(() => {
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = prev
    }
  }, [])
  useEffect(() => {
    if (!toast) return
    const id = setTimeout(() => setToast(null), 2200)
    return () => clearTimeout(id)
  }, [toast])

  const sourcePicker = (theme: 'dark' | 'light') => (
    <div className={`inline-flex rounded-lg p-0.5 text-xs ${theme === 'dark' ? 'bg-black/60 backdrop-blur' : 'border bg-muted'}`}>
      {SOURCES.map((s) => (
        <button
          key={s.id}
          type="button"
          title={s.hint}
          onClick={() => setSource(s.id)}
          className={`rounded-md px-2.5 py-1 font-medium ${
            s.id === source
              ? theme === 'dark'
                ? 'bg-white text-black'
                : 'bg-background text-foreground shadow-sm'
              : theme === 'dark'
                ? 'text-white/70 hover:text-white'
                : 'text-muted-foreground hover:text-foreground'
          }`}
        >
          {s.label}
        </button>
      ))}
    </div>
  )
  const V = variant.Component
  return (
    <div className="fixed inset-0 z-[60]">
      <V
        key={variant.key}
        an={an}
        live={live}
        player={player}
        source={source}
        sourcePicker={sourcePicker}
        nav={(page) => setToast(`「${page}」頁還在討論，這個原型只做即時訓練`)}
      />
      {toast && (
        <div className="fixed left-1/2 top-6 z-[100] -translate-x-1/2 rounded-full bg-fuchsia-600 px-4 py-2 text-sm text-white shadow-xl">{toast}</div>
      )}
      <PrototypeSwitcher variants={VARIANTS} />
    </div>
  )
}
