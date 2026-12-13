import { lazy } from 'react'
import { Navigate } from 'react-router'
import type { RouteDef } from '@/app/registry'

/**
 * 只在開發模式：/dev/hud 用假資料把 components/hud 每個元件擺一次。不進導覽列。
 * 正式建置時 import.meta.env.DEV 是 false：展示頁整個不打包，開這個網址轉回首頁（不顯示空白頁）。
 */
const route = {
  path: '/dev/hud',
  Component: import.meta.env.DEV ? lazy(() => import('./HudDemo')) : () => <Navigate to="/" replace />,
} satisfies RouteDef

export default route
