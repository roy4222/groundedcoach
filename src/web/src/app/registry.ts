import type { ComponentType } from 'react'
import type { Lang } from '@/lib/i18n'

/**
 * 前端外掛點：之後的畫面票只新增檔，不改這裡。
 * - `features/<畫面>/route.tsx` 預設匯出 RouteDef：自動成為一條路由。Component 用 `lazy()` 延後載入。
 * - `features/<畫面>/global.tsx` 預設匯出元件：每一頁都渲染（全域浮層，例如休息計時）。
 */
export type RouteDef = {
  path: string
  Component: ComponentType
  /** 有填才出現在導覽列；order 小的在前 */
  nav?: { label: Record<Lang, string>; order: number }
}

/** 把 `import.meta.glob` 掃到的 route.tsx 變成路由表；格式錯或路徑重複直接丟錯（開站就看得到）。 */
export function collectRoutes(modules: Record<string, RouteDef>): RouteDef[] {
  const seen = new Map<string, string>()
  return Object.keys(modules)
    .sort()
    .map((file) => {
      const def = modules[file]
      if (!def || typeof def.path !== 'string' || !def.path.startsWith('/') || !def.Component)
        throw new Error(`${file}：預設匯出要是 {path: '/…', Component, nav?}`)
      const other = seen.get(def.path)
      if (other) throw new Error(`路徑 ${def.path} 重複：${other}、${file}`)
      seen.set(def.path, file)
      return def
    })
}

export function navEntries(routes: RouteDef[]): (RouteDef & Required<Pick<RouteDef, 'nav'>>)[] {
  return routes
    .filter((r): r is RouteDef & Required<Pick<RouteDef, 'nav'>> => r.nav !== undefined)
    .sort((a, b) => a.nav.order - b.nav.order || a.path.localeCompare(b.path))
}

export const routes = collectRoutes(
  import.meta.glob<RouteDef>('../features/*/route.tsx', { eager: true, import: 'default' }),
)

export const globals = Object.entries(
  import.meta.glob<ComponentType>('../features/*/global.tsx', { eager: true, import: 'default' }),
)
  .sort(([a], [b]) => a.localeCompare(b))
  .map(([file, Component]) => ({ file, Component }))
