import { useEffect, useRef, type ReactNode } from 'react'
import { useStrings } from '@/lib/i18n'
import { NUM, StatusChip, type Status } from './blocks'
import { revealCard } from './geometry'
import strings from './hud.strings'

/**
 * 一下一張小卡：value 是大數字（分數或幾項要改），unit 是緊跟在大數字後面的小字（例：「項要改」，不讓「1」看不出是什麼）；
 * segs 是每項檢查的狀態色條；note 一行說明（例：沒算的原因）；dim＝沒計入；extra 放在色條下面（即時頁的速度條，報告頁不給）。
 */
export type RepCard = {
  n: number
  value: ReactNode
  unit?: string
  segs: Status[]
  note?: string
  dim?: boolean
  extra?: ReactNode
  /** 掛在小卡上的 data-* 屬性（鍵不含 data-；即時頁的結算、定案時間，量延遲用）；undefined 的不掛 */
  data?: Record<string, string | undefined>
}

/**
 * 卡寬照列寬分：列裡剛好放整數張（每張至少 96 px、間距 8 px），左右兩邊都不會露出半張卡（ROY-764 驗收第 4 項：
 * 以前固定 124 px，手機 350 px 寬的列放 2.65 張，捲到最新一張時第一張被左邊切掉）。用容器查詢，看的是列本身的寬度。
 */
const CARD_W =
  'w-[calc((100%_-_0.5rem)/2)] @min-[304px]:w-[calc((100%_-_1rem)/3)] @min-[408px]:w-[calc((100%_-_1.5rem)/4)] @min-[512px]:w-[calc((100%_-_2rem)/5)] @min-[616px]:w-[calc((100%_-_2.5rem)/6)]'

/**
 * 每下小卡列：current 那一下框起來，並自動捲進畫面；點小卡呼叫 onSelect(n)。
 * 捲動對齊卡片左緣（revealCard 的 starts、加上 scroll-snap），手滑也停在整張卡上。
 */
export function RepStrip({ reps, current, onSelect }: { reps: RepCard[]; current?: number; onSelect?: (n: number) => void }) {
  const t = useStrings(strings)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const strip = ref.current
    if (!strip || current === undefined) return
    const cards = [...strip.querySelectorAll<HTMLElement>('[data-rep]')]
    revealCard(
      strip,
      cards.find((c) => c.dataset.rep === String(current)) ?? null,
      cards.map((c) => c.offsetLeft),
    )
  }, [current, reps.length])
  if (!reps.length) return <p className="py-3 text-sm opacity-50">{t.repsEmpty}</p>
  return (
    <div ref={ref} className="@container relative mt-3 flex snap-x snap-mandatory gap-2 overflow-x-auto pb-1">
      {reps.map((r) => (
        <button
          key={r.n}
          type="button"
          {...Object.fromEntries(Object.entries(r.data ?? {}).map(([k, v]) => [`data-${k}`, v]))}
          data-rep={r.n}
          aria-current={r.n === current || undefined}
          title={r.note}
          onClick={() => onSelect?.(r.n)}
          className={`@container ${CARD_W} shrink-0 snap-start rounded-md border bg-(--gc-stage)/25 px-2.5 pt-1.5 pb-2 text-left ${r.n === current ? 'border-(--gc-accent)' : 'border-current/15'} ${r.dim ? 'opacity-45' : ''}`}
        >
          {/* 卡裡放得下「第 10 下」和「1 項要改」（內容寬約 98 px，卡寬約 120 px）才排同一列；
              窄的卡（手機一列三張）上下排，數字不會擠出卡外。容器查詢量的是卡的內容寬（扣掉框線和左右留白） */}
          <div className="flex flex-col gap-0.5 @min-[98px]:flex-row @min-[98px]:items-start @min-[98px]:justify-between">
            <span className="text-xs whitespace-nowrap opacity-60">{t.rep.replace('{n}', String(r.n))}</span>
            <span className="flex items-baseline gap-0.5 whitespace-nowrap">
              <span className={`${NUM} text-[30px]`}>{r.value}</span>
              {r.unit && <span data-unit className="text-[11px] opacity-70">{r.unit}</span>}
            </span>
          </div>
          <div className="mt-1.5 flex gap-0.5">
            {r.segs.map((s, i) => <StatusChip key={i} status={s} className="h-1.5 flex-1" />)}
          </div>
          {r.extra}
          {r.note && <div className="mt-1 truncate text-[11px] opacity-50">{r.note}</div>}
        </button>
      ))}
    </div>
  )
}
