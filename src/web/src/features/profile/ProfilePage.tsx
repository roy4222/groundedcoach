import { useStrings } from '@/lib/i18n'
import { useProfile } from './api'
import { ProfileForm } from './ProfileForm'
import strings from './strings'

export default function ProfilePage() {
  const t = useStrings(strings)
  const { userId, profile, error } = useProfile()
  return (
    <section className="flex flex-col gap-(--gc-space-4)">
      <h1 className="text-(length:--gc-text-2xl) font-bold">{t.title}</h1>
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
