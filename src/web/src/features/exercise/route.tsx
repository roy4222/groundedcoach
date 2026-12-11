import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.exercise,
  Component: lazy(() => import('./ExercisePage')),
} satisfies RouteDef

export default route
