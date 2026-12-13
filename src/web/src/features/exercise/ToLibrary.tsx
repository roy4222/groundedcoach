import { Navigate, useParams } from 'react-router'
import { PATHS } from '@/app/paths'

/** 舊的動作說明頁併進動作庫（Spec「頁面與路由」）：`/exercise/:id` 轉到 `/exercises#id`，動作庫捲到那個動作。 */
export default function ToLibrary() {
  const { exerciseId = '' } = useParams()
  return <Navigate to={{ pathname: PATHS.exercises, hash: encodeURIComponent(exerciseId) }} replace />
}
