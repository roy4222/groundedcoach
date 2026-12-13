/**
 * API 的錯誤代碼表。錯誤一律回 `{error:{code,message}}`（common.ts 的 ErrorResponse），message 一行英文。
 * 這個檔不匯出 `schemas`，不算概念；mock、api:check、api:list、api.md 都照這張表。
 * status 是 null 的代碼不會當 HTTP 錯誤回，只出現在 JobStatus／stage 的 error（分析途中才發生）。
 * 上傳時就查得出來的回 HTTP 錯誤；分析途中才發現的（例：解碼失敗）放進 JobStatus.error，代碼相同。
 */
export type ErrorCodeInfo = { status: number | null; when: string };

export const ERROR_CODES = {
  bad_request: { status: 400, when: "參數、欄位或 JSON 格式不對（例：少了 exercise、after 不是整數、user_id 格式錯）" },
  unauthorized: { status: 401, when: "沒帶或帶錯 Authorization: Bearer <示範碼>" },
  not_found: { status: 404, when: "job、session、關鍵幀、動作不存在；未知路徑" },
  method_not_allowed: { status: 405, when: "路徑存在但方法不對" },
  media_expired: { status: 410, when: "影片或關鍵幀過了 media.expires_at，已清掉" },
  too_large: { status: 413, when: "上傳超過 limits.max_bytes" },
  not_a_video: { status: 415, when: "上傳的不是影片（MIME 或檔頭不對）" },
  unsupported_codec: { status: 415, when: "是影片，但解不了這種編碼" },
  unsupported_media_type: { status: 415, when: "即時每一下（POST /api/live/reps）的請求不是 multipart/form-data" },
  video_too_long: { status: 422, when: "影片超過 limits.max_duration_sec" },
  decode_failed: { status: 422, when: "影片檔壞掉、讀不出畫面" },
  bad_image: { status: 422, when: "即時每一下的關鍵幀不是 JPEG／PNG、解不開、超過 300 KB，或任一邊不在 256–1568 px" },
  rate_limited: { status: 429, when: "太頻繁；附 Retry-After 標頭（秒）" },
  set_cap: { status: 429, when: "即時每一下：同一組（set_key）問模型的下數到了上限（GC_LIVE_JUDGE_MAX_REPS）" },
  internal: { status: 500, when: "後端自己出錯" },
  busy: { status: 503, when: "即時每一下：同時在問模型的下數滿了（GC_LIVE_JUDGE_CONCURRENCY），不排隊；附 Retry-After" },
  interrupted: { status: null, when: "工作被中斷（重開機、取消）；只出現在 JobStatus／stage 的 error" },
  timeout: { status: null, when: "某一站超時；只出現在 JobStatus／stage 的 error" },
} as const satisfies Record<string, ErrorCodeInfo>;

export type ErrorCode = keyof typeof ERROR_CODES;
