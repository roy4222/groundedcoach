/**
 * 右上角的 3D 小人小視窗（ROY-781，12/13 Boss 定案）：可以拖右下角改大小，或按「−」「＋」。
 * - 大小有上下限（寬螢幕 96–380 px、手機 56–120 px），記在這個瀏覽器（localStorage，寬螢幕和手機分開記）。
 * - 視窗釘在右上角：往下拖右下角放大、往上拖縮小。手機版 Coach G 疊在它上面（z-index 比較高），不會被它蓋掉。
 * - 3D 小人照舊只示範動作（Figure 元件不改）。
 */
import { Minus, Plus } from 'lucide-react'
import { memo, useRef, useState, type PointerEvent } from 'react'
import { Figure as FigureCard } from '@/components/figure/Figure'
import type { ExerciseId } from '@/lib/live/types'

const Figure = memo(FigureCard)
const LIMITS = { wide: [96, 380], narrow: [56, 120] } as const
const DEFAULT = { wide: 150, narrow: 64 } as const
const STEP = 40
const key = (wide: boolean) => `gc.live.figureSize.${wide ? 'wide' : 'narrow'}`

function readSize(wide: boolean): number {
  try {
    const v = Number(globalThis.localStorage?.getItem(key(wide)))
    return v ? clampSize(v, wide) : DEFAULT[wide ? 'wide' : 'narrow']
  } catch {
    return DEFAULT[wide ? 'wide' : 'narrow']
  }
}
export function clampSize(v: number, wide: boolean): number {
  const [lo, hi] = LIMITS[wide ? 'wide' : 'narrow']
  return Math.round(Math.max(lo, Math.min(hi, v)))
}

export function FigureBox({ exerciseId, wide, label, labels }: { exerciseId: ExerciseId; wide: boolean; label: string; labels: { bigger: string; smaller: string; resize: string } }) {
  // 寬螢幕、手機各記各的：換尺寸時重新掛（key），從那個尺寸記的大小開始
  return <Box key={wide ? 'wide' : 'narrow'} exerciseId={exerciseId} wide={wide} label={label} labels={labels} />
}

function Box({ exerciseId, wide, label, labels }: { exerciseId: ExerciseId; wide: boolean; label: string; labels: { bigger: string; smaller: string; resize: string } }) {
  const [size, setSize] = useState(() => readSize(wide))
  const drag = useRef<{ y: number; size: number } | null>(null)
  const [lo, hi] = LIMITS[wide ? 'wide' : 'narrow']
  const save = (v: number) => {
    const c = clampSize(v, wide)
    setSize(c)
    try {
      globalThis.localStorage?.setItem(key(wide), String(c))
    } catch {
      // 存不進去就只在這次有效
    }
  }
  const onDown = (e: PointerEvent<HTMLSpanElement>) => {
    e.preventDefault()
    e.stopPropagation()
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = { y: e.clientY, size }
  }
  const onMove = (e: PointerEvent<HTMLSpanElement>) => {
    if (!drag.current) return
    save(drag.current.size + (e.clientY - drag.current.y))
  }
  const onUp = () => {
    drag.current = null
  }
  const btn = 'grid size-6 place-items-center rounded-md bg-(--gc-stage)/70 backdrop-blur disabled:opacity-40'
  return (
    <div data-testid="live-figure" data-size={size} className="absolute top-3 right-3 flex flex-col items-end gap-1">
      <div className="relative">
        <Figure exerciseId={exerciseId} size={size} />
        <span
          data-testid="live-figure-resize"
          role="separator"
          aria-label={labels.resize}
          onPointerDown={onDown}
          onPointerMove={onMove}
          onPointerUp={onUp}
          onPointerCancel={onUp}
          className="absolute -right-1 -bottom-1 size-5 cursor-ns-resize touch-none rounded-br-lg border-r-4 border-b-4 border-(--gc-accent)"
        />
      </div>
      <div className="flex items-center gap-1 text-[11px]">
        <button type="button" data-testid="live-figure-smaller" aria-label={labels.smaller} disabled={size <= lo} onClick={() => save(size - STEP)} className={btn}>
          <Minus aria-hidden className="size-3.5" />
        </button>
        <button type="button" data-testid="live-figure-bigger" aria-label={labels.bigger} disabled={size >= hi} onClick={() => save(size + STEP)} className={btn}>
          <Plus aria-hidden className="size-3.5" />
        </button>
        <span className="rounded-md bg-(--gc-stage)/70 px-2 py-0.5 backdrop-blur">{label}</span>
      </div>
    </div>
  )
}
