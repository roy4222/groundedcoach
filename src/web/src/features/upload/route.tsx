import { lazy } from 'react'
import { PATHS } from '@/app/paths'
import type { RouteDef } from '@/app/registry'

const route = {
  path: PATHS.upload,
  Component: lazy(() => import('./UploadPage')),
  nav: { label: { en: 'Upload', zh: '上傳' }, order: 20 },
} satisfies RouteDef

export default route
