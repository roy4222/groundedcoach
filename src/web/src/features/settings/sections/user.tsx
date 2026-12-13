import { useSetting } from '@/app/user'
import { useStrings } from '@/lib/i18n'
import { Section } from '../Choice'
import strings from '../strings'

export const order = 90
/** 展示用：收在設定頁最下面的「展示用」收合裡（Spec ROY-754：設定頁不像開發者工具）。 */
export const group = 'demo'

export default function UserSection() {
  const t = useStrings(strings)
  const userId = useSetting('userId')
  return (
    <Section title={t.user} hint={t.userHint}>
      <code data-testid="user-id" className="break-all text-(length:--gc-text-sm)">
        {userId}
      </code>
    </Section>
  )
}
