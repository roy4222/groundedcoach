import { useState } from 'react'
import { matchPath, useLocation } from 'react-router'
import { PATHS } from '@/app/paths'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useStrings } from '@/lib/i18n'
import { useProfile } from './api'
import { ProfileForm } from './ProfileForm'
import strings from './strings'

/** 只在首頁與動作說明頁跳（設定頁要能先切示範使用者、切資料來源）。 */
const WHERE = [PATHS.home, PATHS.exercise]
/** 按了「稍後再填」：這個分頁裡、同一位使用者不再跳。 */
const LATER_KEY = 'gc.profile.later'

function laterFor(): string | null {
  try {
    return sessionStorage.getItem(LATER_KEY)
  } catch {
    return null
  }
}

/** 第一次使用（後端回的是預設背景 is_default）就跳出背景表單。 */
export default function FirstVisitProfile() {
  const t = useStrings(strings)
  const { pathname } = useLocation()
  const here = WHERE.some((p) => matchPath(p, pathname))
  const { userId, profile } = useProfile(here)
  const [later, setLater] = useState(laterFor)
  const open = here && profile?.is_default === true && later !== userId

  const skip = () => {
    try {
      sessionStorage.setItem(LATER_KEY, userId)
    } catch {
      // 不給存：只在這次畫面裡不跳
    }
    setLater(userId)
  }

  return (
    <Dialog open={open} onOpenChange={(o) => o || skip()}>
      <DialogContent className="max-h-[92dvh] overflow-y-auto bg-(--gc-bg) sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="text-(length:--gc-text-xl) font-bold">{t.firstTitle}</DialogTitle>
          <DialogDescription>{t.firstIntro}</DialogDescription>
        </DialogHeader>
        {profile && (
          <ProfileForm
            key={userId}
            userId={userId}
            profile={profile}
            secondary={
              <Button type="button" variant="ghost" size="lg" className="min-h-(--gc-tap)" onClick={skip}>
                {t.later}
              </Button>
            }
          />
        )}
      </DialogContent>
    </Dialog>
  )
}
