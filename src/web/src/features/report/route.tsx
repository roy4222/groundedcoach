import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

/** 分析畫面：左邊影片疊骨架和編號，右邊面板（手機上下排）。從進度畫面或紀錄頁連過來，不放導覽列。 */
const route = {
  path: PATHS.report,
  Component: lazy(() => import('./AnalysisPage')),
} satisfies RouteDef

export default route
