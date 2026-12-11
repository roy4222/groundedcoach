import { DEMO_USERS } from '@contracts/user_profile'
import { newUserId, USER_ID_PATTERN, useSetting } from '@/app/user'
import { useStrings } from '@/lib/i18n'
import { setSetting } from '@/lib/settings'
import { Choice, Section } from '../Choice'
import strings from './demo_users.strings'

export const order = 80

/** 切到示範使用者前，先把自己的代號記在這裡，切回「我自己」時還原。 */
const OWN_KEY = 'gc.ownUserId'

type DemoId = (typeof DEMO_USERS)[number]
const isDemo = (id: string): id is DemoId => (DEMO_USERS as readonly string[]).includes(id)

function readOwn(): string | null {
  try {
    return localStorage.getItem(OWN_KEY)
  } catch {
    return null
  }
}

function switchTo(next: 'own' | DemoId, current: string) {
  if (next === 'own') {
    const own = readOwn()
    setSetting('userId', own && USER_ID_PATTERN.test(own) && !isDemo(own) ? own : newUserId())
    return
  }
  if (!isDemo(current))
    try {
      localStorage.setItem(OWN_KEY, current)
    } catch {
      // 存不了：切回來時給一組新的代號
    }
  setSetting('userId', next)
}

/** 設定頁區塊：切到合約的 3 位示範使用者（展示用），或切回自己的隨機代號。 */
export default function DemoUsersSection() {
  const t = useStrings(strings)
  const userId = useSetting('userId')
  const value = isDemo(userId) ? userId : 'own'
  const options = (['own', ...DEMO_USERS] as const).map((v) => ({ value: v, label: t[v], description: t[`${v}_desc`] }))
  return (
    <Section title={t.title} hint={t.hint}>
      <Choice name="demo-user" value={value} options={options} onChange={(v) => switchTo(v, userId)} />
    </Section>
  )
}
