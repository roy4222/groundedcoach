/**
 * 瀏覽器端姿勢模型：public/pose/models 底下真的有哪幾個（ROY-764 後續）。
 * vite.config.ts 在開 dev server、建置時呼叫，結果寫進 `import.meta.env.VITE_POSE_MODELS`，即時頁的齒輪選單只列這些。
 * 部署版只放 lite＋full（heavy 超過 Workers 單檔 25 MiB，見 scripts/pose-assets.ts），選單就不會出現選了開不起來的 heavy。
 */
import { existsSync } from 'node:fs'
import { join } from 'node:path'

const SIZES = ['lite', 'full', 'heavy'] as const

/** 照 lite、full、heavy 的順序，回傳 `<publicDir>/pose/models/pose_landmarker_<size>.task` 存在的那些。 */
export function poseModelsIn(publicDir: string): string[] {
  return SIZES.filter((size) => existsSync(join(publicDir, 'pose/models', `pose_landmarker_${size}.task`)))
}
