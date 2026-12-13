import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'
import ToLibrary from './ToLibrary'

/** 舊網址留著：只轉址，不再有自己的畫面（內容在動作庫 features/exercises）。 */
const route = {
  path: PATHS.exercise,
  Component: ToLibrary,
} satisfies RouteDef

export default route
