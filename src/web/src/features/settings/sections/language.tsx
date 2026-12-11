import { useSetting } from '@/app/user'
import { useStrings, type Lang } from '@/lib/i18n'
import { setSetting } from '@/lib/settings'
import { Choice, Section } from '../Choice'
import strings from '../strings'

export const order = 10

/** 語言名稱用各自的語言寫（不翻譯），切錯了也找得回來。 */
const OPTIONS: { value: Lang; label: string }[] = [
  { value: 'en', label: 'English' },
  { value: 'zh', label: '中文' },
]

export default function LanguageSection() {
  const t = useStrings(strings)
  const lang = useSetting('lang')
  return (
    <Section title={t.language} hint={t.languageHint}>
      <Choice name="lang" value={lang} options={OPTIONS} onChange={(v) => setSetting('lang', v)} />
    </Section>
  )
}
