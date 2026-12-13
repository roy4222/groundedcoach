/** PROTOTYPE：底部浮動切換列（← 版本 →），只在開發模式出現。改網址的 ?variant=，重新整理也停在同一版。 */
import { useEffect } from 'react'
import { useSearchParams } from 'react-router'

export function PrototypeSwitcher({ variants }: { variants: { key: string; name: string }[] }) {
  const [params, setParams] = useSearchParams()
  const current = params.get('variant') ?? variants[0].key
  const i = Math.max(0, variants.findIndex((v) => v.key === current))
  const go = (d: number) => {
    const next = variants[(i + d + variants.length) % variants.length]
    const p = new URLSearchParams(params)
    p.set('variant', next.key)
    setParams(p, { replace: true })
  }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return
      if (e.key === 'ArrowLeft') go(-1)
      if (e.key === 'ArrowRight') go(1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })
  if (!import.meta.env.DEV) return null
  return (
    <div className="fixed bottom-4 left-1/2 z-[100] flex -translate-x-1/2 items-center gap-1 rounded-full border-2 border-fuchsia-400 bg-white px-1 py-1 font-sans text-sm text-black shadow-2xl">
      <button type="button" onClick={() => go(-1)} className="grid size-8 place-items-center rounded-full hover:bg-black/10" aria-label="上一版">
        ←
      </button>
      <span className="min-w-56 px-2 text-center font-semibold">
        原型 {variants[i].key}（{variants[i].name}）
      </span>
      <button type="button" onClick={() => go(1)} className="grid size-8 place-items-center rounded-full hover:bg-black/10" aria-label="下一版">
        →
      </button>
    </div>
  )
}
