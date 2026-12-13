import { lazy } from 'react'
import type { RouteDef } from '@/app/registry'

/** 重播的起點：看這場紀錄是什麼、按開始。從「連不上」提示或設定頁過來，不放導覽列。 */
const route = {
  path: '/replay',
  Component: lazy(() => import('./ReplayPage')),
} satisfies RouteDef

export default route
