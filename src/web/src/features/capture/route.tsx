import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 頁面內錄一組（`/capture?exercise=<動作>`）；從動作說明頁連進來，不放導覽列。 */
const route = {
  path: PATHS.capture,
  Component: lazy(() => import('./CapturePage')),
} satisfies RouteDef

export default route
