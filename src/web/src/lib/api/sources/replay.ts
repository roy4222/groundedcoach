import { replayFetch, runBase } from '@/features/replay/recording'
import type { Source } from '../source'

/**
 * replay：播真後端錄下的一場（`public/replay/<run>/`，由 `scripts/record-replay.mjs` 產生）。
 * 不走網路：fetch 照目前播到的時間回錄下的回應；base 指到那場的資料夾，關鍵幀這類直接用網址的也拿得到。
 * manifest 的 source 不是 live-backend 就拒絕載入（回 503 replay_rejected＋原因）。
 */
export default {
  mode: 'replay',
  base: runBase,
  headers: () => ({}),
  fetch: replayFetch,
} satisfies Source
