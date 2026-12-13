import { useId } from 'react'
import { ProfileForm } from '@/features/profile/ProfileForm'
import { useProfile } from '@/features/profile/api'
import strings from '@/features/profile/strings'
import { useStrings } from '@/lib/i18n'

export const order = 40

/**
 * 設定頁「你的背景」：原本背景頁的 7 欄表單整份搬進來（Spec ROY-754 第 70 條；第一次進站不再彈出）。
 * 表單、驗證、存檔都沿用背景頁（features/profile）的元件，這裡只放外框：設定頁就是背景頁的新家，
 * 兩邊共用同一份，不另抄一份會分岔的表單。切示範使用者時 userId 換了，表單跟著重抓、重掛。
 */
export default function ProfileSection() {
  const t = useStrings(strings)
  const titleId = useId()
  const { userId, profile, error } = useProfile()
  return (
    <section aria-labelledby={titleId} data-testid="settings-profile" className="flex flex-col gap-(--gc-space-2)">
      <h2 id={titleId} className="text-(length:--gc-text-lg) font-semibold">
        {t.title}
      </h2>
      {profile?.is_demo && <p className="text-(length:--gc-text-sm) text-(--gc-muted)">{t.demoNote}</p>}
      {error ? (
        <p role="alert" className="text-(--gc-status-fix)">
          {t.loadFailed.replace('{msg}', error.message)}
        </p>
      ) : profile ? (
        <ProfileForm key={userId} userId={userId} profile={profile} />
      ) : (
        <p className="text-(--gc-muted)">{t.loading}</p>
      )}
    </section>
  )
}
