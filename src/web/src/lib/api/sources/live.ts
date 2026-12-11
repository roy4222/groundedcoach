import { getSetting } from '@/lib/settings'
import type { Source } from '../source'

/**
 * 守門標頭：照 C1c 的 `contracts/api.md`（`Authorization: Bearer <示範碼>`）。
 * C1c 合併前先用常數佔位；名稱有變只改這兩行。
 */
export const GUARD_HEADER = 'Authorization'
export const GUARD_SCHEME = 'Bearer'

/**
 * live：直接打後端入口（Pi 的對外網址，只開 `/api/`）。網址與通行碼來自設定（apiBase、accessCode），
 * repo 裡不寫真網址。apiBase 是空字串時打同源。
 */
export default {
  mode: 'live',
  base: () => getSetting('apiBase').replace(/\/+$/, ''),
  headers: (): Record<string, string> => {
    const code = getSetting('accessCode')
    return code ? { [GUARD_HEADER]: `${GUARD_SCHEME} ${code}` } : {}
  },
} satisfies Source
