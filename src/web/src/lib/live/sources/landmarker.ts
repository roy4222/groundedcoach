/**
 * 瀏覽器端 MediaPipe Pose Landmarker，用到才載入：`loadPoseDetector` 第一次被呼叫才動態 import 套件、下載 wasm 與模型。
 * - 檔案：`/pose/wasm/vision_wasm_internal.{js,wasm}`、`/pose/models/pose_landmarker_<size>.task`，
 *   由 `scripts/pose-assets.ts` 放進 public/pose/（不進 git）。預設 full，可選 lite、heavy。
 * - 先試 GPU，建不起來退 CPU。模型位元組下載一次後留在記憶體，重開來源不再下載。
 * - MediaPipe 會每 60 秒（和 close 時）把使用統計 POST 到 odml.pa.googleapis.com（套件 README 的 Privacy Notice），
 *   套件沒有關掉的選項。所以載入前先包一層 fetch：送到這個網域的直接失敗、不出網路；套件收到失敗就停掉自己的計時器。
 */
import type { Landmark } from '../types'

export type ModelSize = 'lite' | 'full' | 'heavy'

export type PoseDetector = {
  readonly model: ModelSize
  readonly delegate: 'GPU' | 'CPU'
  /** 推論一幀；這幀沒人回 null。timestampMs 會自動調成嚴格遞增（MediaPipe VIDEO 模式要求）。 */
  detect(video: HTMLVideoElement, timestampMs: number): Landmark[] | null
  close(): void
}

export const POSE_ASSET_BASE = '/pose'
const METRICS_HOST = 'odml.pa.googleapis.com'
const GUARD = Symbol.for('groundedcoach.blockUsageMetrics')

const modelBytes = new Map<string, Promise<Uint8Array<ArrayBuffer>>>()

function fetchModel(url: string): Promise<Uint8Array<ArrayBuffer>> {
  let bytes = modelBytes.get(url)
  if (!bytes) {
    bytes = fetch(url).then(async (res) => {
      // dev server 找不到檔會回 SPA 的 index.html（200），一起當成沒有
      if (!res.ok || res.headers.get('content-type')?.includes('text/html'))
        throw new Error(`pose model missing: ${url} (run: node src/web/scripts/pose-assets.ts)`)
      return new Uint8Array(await res.arrayBuffer())
    })
    bytes.catch(() => modelBytes.delete(url))
    modelBytes.set(url, bytes)
  }
  return bytes
}

export async function loadPoseDetector(model: ModelSize = 'full', base = POSE_ASSET_BASE): Promise<PoseDetector> {
  blockUsageMetrics()
  const [{ FilesetResolver, PoseLandmarker }, bytes] = await Promise.all([
    import('@mediapipe/tasks-vision'),
    fetchModel(`${base}/models/pose_landmarker_${model}.task`),
  ])
  const fileset = await FilesetResolver.forVisionTasks(`${base}/wasm`)
  const create = (delegate: 'GPU' | 'CPU') =>
    PoseLandmarker.createFromOptions(fileset, {
      baseOptions: { modelAssetBuffer: bytes.slice(), delegate },
      runningMode: 'VIDEO',
      numPoses: 1,
    })
  let delegate: 'GPU' | 'CPU' = 'GPU'
  const landmarker = await create('GPU').catch(() => {
    delegate = 'CPU'
    return create('CPU')
  })
  let last = -Infinity
  return {
    model,
    delegate,
    detect(video, timestampMs) {
      last = timestampMs > last ? timestampMs : last + 1
      const pose = landmarker.detectForVideo(video, last).landmarks[0]
      return pose ? pose.map((q): Landmark => [q.x, q.y, q.visibility ?? 0]) : null
    },
    close: () => landmarker.close(),
  }
}

/** 包一層 fetch：送到 MediaPipe 使用統計網域的請求直接失敗（不出網路），其他照舊。重複呼叫只包一次。 */
export function blockUsageMetrics(g: { fetch: typeof fetch } = globalThis): void {
  const inner = g.fetch as typeof fetch & { [GUARD]?: true }
  if (typeof inner !== 'function' || inner[GUARD]) return
  const guarded = (input: RequestInfo | URL, init?: RequestInit) =>
    hostOf(input) === METRICS_HOST
      ? Promise.reject(new TypeError(`blocked MediaPipe usage metrics (${METRICS_HOST})`))
      : inner.call(g, input, init)
  g.fetch = Object.assign(guarded, { [GUARD]: true as const })
}

function hostOf(input: RequestInfo | URL): string {
  try {
    return new URL(input instanceof Request ? input.url : String(input), 'http://localhost').hostname
  } catch {
    return ''
  }
}
