import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 即時訓練：`/live` 先選動作，`/live/:exerciseId` 直播（ROY-764）。導覽由外殼固定列（App.tsx），這裡不填 nav。 */
const route = {
  path: PATHS.live,
  Component: lazy(() => import('./LivePage')),
} satisfies RouteDef

export default route
