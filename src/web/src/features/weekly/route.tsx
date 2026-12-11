import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 每週分析（`/weekly`）：每週練多少、最常犯的錯、節奏趨勢。 */
const route = {
  path: PATHS.weekly,
  Component: lazy(() => import('./WeeklyPage')),
  nav: { label: { en: 'Weekly', zh: '每週' }, order: 60 },
} satisfies RouteDef

export default route
