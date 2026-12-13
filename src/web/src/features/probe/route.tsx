import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

// 不放導覽列：只給測展示手機的人直接開 /probe。
const route = {
  path: PATHS.probe,
  Component: lazy(() => import('./ProbePage')),
} satisfies RouteDef

export default route
