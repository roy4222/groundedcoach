import { lazy } from 'react'
import type { RouteDef } from '@/app/registry'

/** 只在開發模式：/dev/hud 用假資料把 components/hud 每個元件擺一次。不進導覽列，正式建置什麼都不渲染（也不打包展示頁）。 */
const route = {
  path: '/dev/hud',
  Component: import.meta.env.DEV ? lazy(() => import('./HudDemo')) : () => null,
} satisfies RouteDef

export default route
