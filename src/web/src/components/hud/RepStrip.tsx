import { useEffect, useRef, type ReactNode } from 'react'
import { useStrings } from '@/lib/i18n'
import { NUM, StatusChip, type Status } from './blocks'
import { revealCard } from './geometry'
import strings from './hud.strings'

/**
 * 一下一張小卡：value 是大數字（分數或幾項要改），unit 是緊跟在大數字後面的小字（例：「項要改」，不讓「1」看不出是什麼）；
 * segs 是每項檢查的狀態色條；note 一行說明（例：沒算的原因）；dim＝沒計入。
 */
export type RepCard = { n: number; value: ReactNode; unit?: string; segs: Status[]; note?: string; dim?: boolean }

/** 每下小卡列：current 那一下框起來，並自動捲進畫面；點小卡呼叫 onSelect(n)。 */
export function RepStrip({ reps, current, onSelect }: { reps: RepCard[]; current?: number; onSelect?: (n: number) => void }) {
  const t = useStrings(strings)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const strip = ref.current
    if (strip && current !== undefined) revealCard(strip, strip.querySelector<HTMLElement>(`[data-rep="${current}"]`))
  }, [current, reps.length])
  if (!reps.length) return <p className="py-3 text-sm opacity-50">{t.repsEmpty}</p>
  return (
    <div ref={ref} className="relative mt-3 flex gap-2 overflow-x-auto pb-1">
      {reps.map((r) => (
        <button
          key={r.n}
          type="button"
          data-rep={r.n}
          aria-current={r.n === current || undefined}
          title={r.note}
          onClick={() => onSelect?.(r.n)}
          className={`w-[124px] shrink-0 rounded-md border bg-(--gc-stage)/25 px-2.5 pt-1.5 pb-2 text-left ${r.n === current ? 'border-(--gc-accent)' : 'border-current/15'} ${r.dim ? 'opacity-45' : ''}`}
        >
          <div className="flex items-start justify-between">
            <span className="text-xs opacity-60">{t.rep.replace('{n}', String(r.n))}</span>
            <span className="flex items-baseline gap-0.5">
              <span className={`${NUM} text-[30px]`}>{r.value}</span>
              {r.unit && <span data-unit className="text-[11px] opacity-70">{r.unit}</span>}
            </span>
          </div>
          <div className="mt-1.5 flex gap-0.5">
            {r.segs.map((s, i) => <StatusChip key={i} status={s} className="h-1.5 flex-1" />)}
          </div>
          {r.note && <div className="mt-1 truncate text-[11px] opacity-50">{r.note}</div>}
        </button>
      ))}
    </div>
  )
}
