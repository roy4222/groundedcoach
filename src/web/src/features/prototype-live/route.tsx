// PROTOTYPE（丟棄用）：即時訓練畫面的三個版本，掛在原本留好的 /live 路徑。
import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.live,
  Component: lazy(() => import('./LivePrototype')),
  nav: { label: { en: 'Live (prototype)', zh: '即時（原型）' }, order: 5 },
} satisfies RouteDef

export default route
