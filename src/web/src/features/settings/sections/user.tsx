import { useSetting } from '@/app/user'
import { useStrings } from '@/lib/i18n'
import { Section } from '../Choice'
import strings from '../strings'

export const order = 90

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
