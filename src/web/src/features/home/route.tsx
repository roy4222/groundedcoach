import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.home,
  Component: lazy(() => import('./HomePage')),
  nav: { label: { en: 'Home', zh: '首頁' }, order: 10 },
} satisfies RouteDef

export default route
