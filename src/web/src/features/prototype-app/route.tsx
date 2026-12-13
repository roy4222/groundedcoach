// PROTOTYPE（丟棄用）第二版：版本 A 當主畫面＋其他頁＋接真後端。
import { lazy } from 'react'
import type { RouteDef } from '@/app/registry'

const route = {
  path: '/proto/*',
  Component: lazy(() => import('./App')),
} satisfies RouteDef

export default route
