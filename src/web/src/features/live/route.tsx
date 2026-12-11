import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 即時頁。次數、提示、疊圖都是外掛（cues/、overlays/、transports/），加新的不用改這個檔。 */
const route = {
  path: PATHS.live,
  Component: lazy(() => import('./LivePage')),
  nav: { label: { en: 'Live', zh: '即時' }, order: 40 },
} satisfies RouteDef

export default route
