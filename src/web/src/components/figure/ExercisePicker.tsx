import { Camera } from 'lucide-react'
import type { KeyboardEvent } from 'react'
import type { z } from 'zod'
import type { Catalog } from '@contracts/catalog'
import { useGet } from '@/lib/api/useGet'
import { useLang, useStrings } from '@/lib/i18n'
import { Figure } from './Figure'
import strings from './figure.strings'

type Exercise = z.output<typeof Catalog>['exercises'][number]
type View = NonNullable<Exercise['camera']>['views'][number]

export type ExercisePickerProps = {
  /** 點一張卡（或聚焦後按 Enter／空白鍵）時呼叫，帶目錄的動作代號（例 `bicep_curl`）。 */
  onPick: (exerciseId: string) => void
  /** 每張卡上小人的邊長（CSS px）。預設 140。卡片的最小寬度跟著它算，放不下就自動換行。 */
  figureSize?: number
}

/**
 * 先選動作：目錄（GET /api/exercises）裡可以練的動作每個一張卡，卡上有小人在做那個動作、動作名稱、建議拍攝角度。
 * 即將推出（coming_soon）的不列。即時頁、上傳頁、總覽、動作庫共用；頁面標題由頁面自己放。
 *
 * 卡片用 div role=button 而不是 <button>：小人裡有 3D 元件自己的 <button>（放大用），會變成巢狀 button。
 * 卡上的小人設成不能互動（inert），整張卡只做「選這個動作」一件事。
 */
export function ExercisePicker({ onPick, figureSize = 140 }: ExercisePickerProps) {
  const t = useStrings(strings)
  const lang = useLang()
  const { data, error, reload } = useGet<z.output<typeof Catalog>>('/api/exercises')

  if (error)
    return (
      <div role="alert" className="flex flex-col items-start gap-(--gc-space-2)">
        {t.loadFailed.replace('{msg}', error.message)}
        <button
          type="button"
          onClick={reload}
          className="min-h-(--gc-tap) rounded-(--gc-radius) border border-current/20 px-(--gc-space-4) font-medium hover:border-(--gc-accent)"
        >
          {t.retry}
        </button>
      </div>
    )
  if (!data) return <p className="opacity-60">{t.loading}</p>
  const available = data.exercises.filter((e) => e.status === 'available')
  if (available.length === 0) return <p className="opacity-60">{t.none}</p>

  const views = (list: readonly View[]) => list.map((v) => t[`view_${v}`]).join(t.viewSep)
  const onKey = (id: string) => (e: KeyboardEvent) => {
    if (e.key !== 'Enter' && e.key !== ' ') return
    e.preventDefault() // 空白鍵不要捲頁
    onPick(id)
  }

  return (
    <ul
      aria-label={t.listLabel}
      data-testid="exercise-picker"
      className="grid gap-(--gc-space-3)"
      // 卡片最小寬＝小人＋淺色卡邊（12）＋卡片內距（24）＋框線（2）
      style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${figureSize + 38}px, 1fr))` }}
    >
      {available.map((e) => (
        <li key={e.id} className="flex">
          <div
            role="button"
            tabIndex={0}
            data-exercise={e.id}
            onClick={() => onPick(e.id)}
            onKeyDown={onKey(e.id)}
            className="flex flex-1 cursor-pointer flex-col items-center gap-(--gc-space-3) rounded-[calc(var(--gc-radius)+0.25rem)] border border-current/10 bg-(--gc-panel) p-(--gc-space-3) transition-colors hover:border-(--gc-accent) focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--gc-accent)"
          >
            {/* 動作檔照目錄的 motion_id；還沒填（null）就用動作代號找同名的動作檔 */}
            <Figure exerciseId={e.motion_id ?? e.id} size={figureSize} interactive={false} />
            <span className="flex w-full flex-col gap-(--gc-space-1)">
              <span className="text-[15px] leading-snug font-semibold">{e.name[lang]}</span>
              {e.camera && (
                <span data-testid="picker-views" className="inline-flex items-center gap-(--gc-space-1) text-(length:--gc-text-xs) text-(--gc-accent)">
                  <Camera aria-hidden className="size-3.5 shrink-0" />
                  <span className="sr-only">{t.viewsLabel}</span>
                  {views(e.camera.views)}
                </span>
              )}
            </span>
          </div>
        </li>
      ))}
    </ul>
  )
}
