import { useStrings } from '@/lib/i18n'
import type { CheckSectionDef, CheckSectionProps } from './index'
import strings from './sections.strings'

/** 查核改寫過的句子：展開看得到改寫前的原句（verifier.original_text），逐字不改。改寫原因建議面板已經寫在句子下面。 */
function OriginalText(props: CheckSectionProps) {
  const t = useStrings(strings)
  if (props.target !== 'sentence' || props.sentence.verifier.original_text === null) return null
  return (
    <div data-section="original_text" className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm)">
      <h4 className="text-(length:--gc-text-xs) font-semibold">{t.originalTitle}</h4>
      <blockquote data-original-text className="border-l-2 border-dashed border-(--gc-muted) pl-(--gc-space-2) text-(--gc-muted)">
        {props.sentence.verifier.original_text}
      </blockquote>
    </div>
  )
}

export default {
  id: 'original_text',
  order: 10,
  target: 'sentence',
  when: (p) => p.target === 'sentence' && p.sentence.verifier.original_text !== null,
  Component: OriginalText,
} satisfies CheckSectionDef
