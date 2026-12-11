import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.profile,
  Component: lazy(() => import('./ProfilePage')),
  nav: { label: { en: 'Profile', zh: '背景' }, order: 50 },
} satisfies RouteDef

export default route
