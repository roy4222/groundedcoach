import { lazy } from 'react'
import { Navigate } from 'react-router'
import type { RouteDef } from '@/app/registry'

/**
 * 只在開發模式：/dev/figure 擺選動作元件和一個大小人（ROY-760）。不進導覽列、不進 PATHS。
 * 正式建置時 import.meta.env.DEV 是 false：展示頁整個不打包，開這個網址轉回首頁（不顯示空白頁）。
 */
const route = {
  path: '/dev/figure',
  Component: import.meta.env.DEV ? lazy(() => import('./FigureDemoPage')) : () => <Navigate to="/" replace />,
} satisfies RouteDef

export default route
