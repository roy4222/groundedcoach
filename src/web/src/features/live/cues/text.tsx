import { TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useLang, useStrings } from '@/lib/i18n'
import strings from '../live.strings'
import type { CueProps } from './index'

/** 一則提示顯示多久，之後淡出。 */
export const CUE_VISIBLE_MS = 4000
const FADE_MS = 600
/** 兩三步外看得到的字級（tokens.css 最大只到 2xl，先放這裡）。 */
const CUE_SIZE = 'clamp(1.25rem, 3.2dvh, 2rem)'

type Shown = { key: number; ruleId: string; text: { en: string; zh: string }; fading: boolean }

/**
 * 文字提示：後端的 `cue` 事件，照介面語言顯示 `text`，幾秒後淡出。
 * 一組最多 3 則由狀態機擋（超過的不會送到這裡）；換下一組時清掉。
 */
export default function TextCues({ feed, snapshot }: CueProps) {
  const lang = useLang()
  const t = useStrings(strings)
  const [shown, setShown] = useState<Shown[]>([])
  const [setNo, setSetNo] = useState(snapshot.setNo)
  const nextKey = useRef(0)

  if (setNo !== snapshot.setNo) {
    setSetNo(snapshot.setNo)
    setShown([])
  }

  useEffect(() => {
    const timers = new Set<ReturnType<typeof setTimeout>>()
    const later = (ms: number, fn: () => void) => {
      const id = setTimeout(() => {
        timers.delete(id)
        fn()
      }, ms)
      timers.add(id)
    }
    const off = feed.subscribe((event) => {
      if (event.type !== 'cue') return
      const key = ++nextKey.current
      setShown((list) => [...list, { key, ruleId: event.rule_id, text: event.text, fading: false }])
      later(CUE_VISIBLE_MS, () => setShown((list) => list.map((c) => (c.key === key ? { ...c, fading: true } : c))))
      later(CUE_VISIBLE_MS + FADE_MS, () => setShown((list) => list.filter((c) => c.key !== key)))
    })
    return () => {
      off()
      timers.forEach(clearTimeout)
    }
  }, [feed])

  return (
    <ul
      aria-label={t.cueLabel}
      aria-live="assertive"
      className="pointer-events-none absolute inset-x-0 bottom-0 flex flex-col gap-(--gc-space-2) p-(--gc-space-3)"
    >
      {shown.map((c) => (
        <li
          key={c.key}
          data-testid="live-cue"
          data-rule-id={c.ruleId}
          data-cue-key={c.key}
          className={`flex items-center gap-(--gc-space-2) rounded-(--gc-radius) bg-(--gc-status-fix-bg) px-(--gc-space-3) py-(--gc-space-2) font-bold leading-tight text-(--gc-status-fix) transition-opacity duration-600 ${c.fading ? 'opacity-0' : 'opacity-100'}`}
          style={{ fontSize: CUE_SIZE }}
        >
          <TriangleAlert aria-hidden className="size-[1.1em] shrink-0" />
          {c.text[lang]}
        </li>
      ))}
    </ul>
  )
}
