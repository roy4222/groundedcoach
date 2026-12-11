import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 獨立的 3D 示範頁（ROY-653）：不進導覽列，直接開 `/preview?move=bicep_curl`。 */
const route = {
  path: PATHS.preview,
  Component: lazy(() => import('./PreviewDemoPage')),
} satisfies RouteDef

export default route
