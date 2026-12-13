import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.exercises,
  Component: lazy(() => import('./ExercisesPage')),
} satisfies RouteDef

export default route
