import type { Source } from '../source'

/** mock：同源的 Worker 回合約範例檔（Worker 那邊由 C1c 接）。不帶守門標頭。 */
export default {
  mode: 'mock',
  base: () => '',
  headers: () => ({}),
} satisfies Source
