import { useStrings } from '@/lib/i18n'
import strings from './hud.strings'
import type { OverlayProps } from './index'

/**
 * 次數的字高：用畫面高度的比例，手機放在兩三步外也看得到（驗收：390×844 下至少 15%）。
 * tokens.css 沒有這麼大的字級，先放這裡；Carl 的原型到了再搬進 token。
 */
const COUNT_SIZE = '22dvh'

export const order = 10

/** 大字次數：開始後一直顯示，一組結束後留著最後的數字。 */
export default function Hud({ snapshot }: OverlayProps) {
  const t = useStrings(strings)
  if (snapshot.state === 'idle') return null
  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 flex items-baseline gap-(--gc-space-2) p-(--gc-space-3)">
      <output
        data-testid="live-count"
        aria-label={t.countLabel}
        className="font-black leading-none tabular-nums text-(--gc-accent-fg) text-shadow-lg"
        style={{ fontSize: COUNT_SIZE }}
      >
        {snapshot.count}
      </output>
      <span className="text-(length:--gc-text-xl) font-bold text-(--gc-accent-fg) text-shadow-lg">
        {t.reps}
      </span>
    </div>
  )
}
