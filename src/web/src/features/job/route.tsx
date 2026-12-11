import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 分析中畫面：上傳完轉過來，網址帶 job_id。不放導覽列。 */
const route = {
  path: PATHS.job,
  Component: lazy(() => import('./JobPage')),
} satisfies RouteDef

export default route
