/**
 * 上傳限制（Limits）：GET /api/limits。前端上傳前先擋，後端照樣再擋一次（超過回 413 too_large）。
 * Cloudflare 代理層單一請求上限 100 MB、回應逾時 125 秒，所以 max_bytes 要留餘裕、分析一律非同步。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Str } from "./common.ts";

/** Cloudflare 代理層的單一請求上限（100 MB，十進位算，比 MiB 嚴）。 */
export const CLOUDFLARE_MAX_BYTES = 100_000_000;
/** 上傳是 multipart：檔案外面還有表頭與其他欄位，max_bytes 至少留這麼多給它們。 */
export const MULTIPART_MARGIN_BYTES = 1_000_000;

export const Limits = z.strictObject({
  max_bytes: z
    .int()
    .min(1)
    .max(CLOUDFLARE_MAX_BYTES - MULTIPART_MARGIN_BYTES, {
      error: `max_bytes 要小於 Cloudflare 的上限 ${CLOUDFLARE_MAX_BYTES}，並留 ${MULTIPART_MARGIN_BYTES} 給 multipart 表頭`,
    }),
  max_duration_sec: z.number().min(1).max(600),
  /** 收哪些 MIME 類型。 */
  accepted_types: z.array(Str.regex(/^video\/[a-z0-9.+-]+$/, { error: "要是 video/* 的 MIME 類型" })).min(1),
});

export const schemas = { Limits };

export const contractNames = { limits: "Limits" };

export const endpoints: Endpoint[] = [
  { method: "GET", path: "/api/limits", status: 200, response: "Limits", fixtures: ["default.json"] },
];

export const fixtures: FixtureManifest = {
  "default.json": "Limits",
  "invalid/over_cloudflare_cap.json": { schema: "Limits", expect: "max_bytes 要小於 Cloudflare 的上限" },
};
