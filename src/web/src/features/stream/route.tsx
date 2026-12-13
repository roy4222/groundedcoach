import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 伺服器串流：`/stream` 先選動作，`/stream/:exerciseId` 把鏡頭畫面送後端。不進導覽列（即時頁有入口）。 */
const route = {
  path: PATHS.stream,
  Component: lazy(() => import('./StreamPage')),
} satisfies RouteDef

export default route
