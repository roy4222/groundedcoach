import { useEffect, useState, useSyncExternalStore } from 'react'
import type { z } from 'zod'
import { ProfileUpdate, UserProfile } from '@contracts/user_profile'
import { useSetting } from '@/app/user'
import { api } from '@/lib/api/client'
import { getSetting } from '@/lib/settings'

export type Profile = z.output<typeof UserProfile>
export type ProfileDraft = z.input<typeof ProfileUpdate>
export type Issue = z.core.$ZodIssue

const PATH = '/api/users/{user_id}/profile'
/** mock 的 PUT 不會真的存，存好的背景另記一份在瀏覽器（只在 mock 模式讀）；live 以後端為準。 */
const LOCAL_PREFIX = 'gc.profile.'

/** 背景不合合約：不送出，帶每個欄位的原因（zod issue）。 */
export class ProfileInvalid extends Error {
  override name = 'ProfileInvalid'
  readonly issues: Issue[]
  constructor(issues: Issue[]) {
    super(`背景不合合約 ProfileUpdate：${issues.map((i) => `${i.path.join('.')}: ${i.message}`).join('；')}`)
    this.issues = issues
  }
}

function localCopy(userId: string): Profile | null {
  try {
    const raw = localStorage.getItem(LOCAL_PREFIX + userId)
    const parsed = raw === null ? null : UserProfile.safeParse(JSON.parse(raw))
    return parsed?.success && parsed.data.user_id === userId ? parsed.data : null
  } catch {
    return null
  }
}

export async function loadProfile(userId: string, signal?: AbortSignal): Promise<Profile> {
  if (getSetting('mode') === 'mock') {
    const kept = localCopy(userId)
    if (kept) return kept
  }
  return api.get<Profile>(PATH, { params: { user_id: userId }, signal })
}

/**
 * 存背景的唯一入口：先用合約的 ProfileUpdate 驗，不合就丟 ProfileInvalid、不送 PUT
 * （按鈕以外的路徑，例如表單按 Enter、別的畫面直接呼叫，也擋得住）。
 */
export async function saveProfile(userId: string, draft: unknown): Promise<Profile> {
  const parsed = ProfileUpdate.safeParse(draft)
  if (!parsed.success) throw new ProfileInvalid(parsed.error.issues)
  const saved = await api.put<Profile>(PATH, { params: { user_id: userId }, body: parsed.data })
  if (getSetting('mode') === 'mock')
    try {
      localStorage.setItem(LOCAL_PREFIX + userId, JSON.stringify(saved))
    } catch {
      // 瀏覽器不給存：這次仍算存好，重新整理後回到 mock 的預設值
    }
  bump()
  return saved
}

// 存好了就通知每個用 useProfile 的地方（首次填寫的浮層、背景頁）重抓。
let version = 0
const listeners = new Set<() => void>()
function bump() {
  version++
  for (const l of [...listeners]) l()
}
function onChange(l: () => void) {
  listeners.add(l)
  return () => void listeners.delete(l)
}

/** 目前使用者（設定裡的 userId）的背景；使用者、資料來源換了或存過就重抓。enabled 是 false 時不抓。 */
export function useProfile(enabled = true) {
  const userId = useSetting('userId')
  const mode = useSetting('mode')
  const v = useSyncExternalStore(onChange, () => version)
  const id = `${mode}|${userId}`
  const [state, setState] = useState<{ id: string; v: number; profile: Profile | null; error: Error | null } | null>(null)

  useEffect(() => {
    if (!enabled) return
    const ctl = new AbortController()
    loadProfile(userId, ctl.signal).then(
      (profile) => ctl.signal.aborted || setState({ id, v, profile, error: null }),
      (error: Error) => ctl.signal.aborted || setState({ id, v, profile: null, error }),
    )
    return () => ctl.abort()
  }, [id, userId, v, enabled])

  // 同一位使用者重抓（存過）時先留著舊的，畫面不閃；換人或換來源就不顯示上一位的資料
  const same = state?.id === id
  return { userId, profile: same ? state.profile : null, error: same ? state.error : null, loading: !same || state.v !== v }
}
