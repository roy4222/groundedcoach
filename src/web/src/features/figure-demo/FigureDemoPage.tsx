import { useState, type CSSProperties } from 'react'
import { ExercisePicker } from '@/components/figure/ExercisePicker'
import { Figure } from '@/components/figure/Figure'
import { useStrings } from '@/lib/i18n'
import strings from './strings'

// tokens.css 還沒有轉播風的變數（T1a 加）：先在外層照 Spec 色碼表定義這頁用到的。
const VARS = { '--gc-page': '#141724', '--gc-panel': '#22263a', '--gc-accent': '#38bdf8', color: '#f8fafc' } as CSSProperties

/** /dev/figure：選動作元件（5 張卡）＋ 1 個大小人，同一頁剛好 6 個 WebGL 小人（Spec 上限）。 */
export default function FigureDemoPage() {
  const t = useStrings(strings)
  const [picked, setPicked] = useState<string | null>(null)

  return (
    <section style={VARS} className="flex flex-col gap-(--gc-space-6) rounded-(--gc-radius) bg-(--gc-page) p-(--gc-space-6)">
      <header className="flex flex-col gap-(--gc-space-1)">
        <h1 className="text-(length:--gc-text-2xl) leading-tight font-bold">{t.title}</h1>
        <p className="opacity-70">{t.intro}</p>
      </header>

      <ExercisePicker onPick={setPicked} />

      <p>
        {t.picked}{' '}
        <output data-testid="picked" className="font-mono text-(--gc-accent)">
          {picked ?? t.nothing}
        </output>
      </p>

      <figure className="flex flex-col items-center gap-(--gc-space-2)">
        <Figure exerciseId={picked ?? 'bicep_curl'} size={280} />
        <figcaption className="text-(length:--gc-text-sm) opacity-60">{t.big}</figcaption>
      </figure>
    </section>
  )
}
