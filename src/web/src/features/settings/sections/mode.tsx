import shell from '@/app/strings'
import { useSetting } from '@/app/user'
import { availableModes } from '@/lib/api/source'
import { useStrings } from '@/lib/i18n'
import { setSetting } from '@/lib/settings'
import { Choice, Section } from '../Choice'
import strings from '../strings'

export const order = 20
/** 展示用：收在設定頁最下面的「展示用」收合裡（Spec ROY-754：設定頁不像開發者工具）。 */
export const group = 'demo'

/** 只列出有資料來源檔（lib/api/sources/<模式>.ts）的模式；重播由 D8b1 加檔後自動出現。 */
export default function ModeSection() {
  const t = useStrings(strings)
  const s = useStrings(shell)
  const mode = useSetting('mode')
  const options = availableModes().map((m) => ({ value: m, label: s[`mode_${m}`], description: t[`mode_${m}_desc`] }))
  return (
    <Section title={t.mode} hint={t.modeHint}>
      <Choice name="mode" value={mode} options={options} onChange={(v) => setSetting('mode', v)} />
    </Section>
  )
}
