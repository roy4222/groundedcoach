import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.settings,
  Component: lazy(() => import('./SettingsPage')),
  nav: { label: { en: 'Settings', zh: '設定' }, order: 100 },
} satisfies RouteDef

export default route
