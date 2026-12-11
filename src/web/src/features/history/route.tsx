import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.history,
  Component: lazy(() => import('./HistoryPage')),
  nav: { label: { en: 'History', zh: '紀錄' }, order: 30 },
} satisfies RouteDef

export default route
