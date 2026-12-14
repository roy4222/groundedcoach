/**
 * 健康檢查（Health）：GET /api/health，不用示範碼。看得出連到哪台、哪個 commit、MCP 掛了哪些 namespace。
 * 欄位照 D1e（ROY-682）的 routes/health.py。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Count, Id, Slug } from "./common.ts";

export const Health = z.strictObject({
  status: z.literal("ok"),
  version: Id,
  /** git 短 commit；部署時沒有 .git 用 GC_COMMIT，都沒有填 unknown。 */
  commit: Id,
  hostname: Id,
  /** 跑分析的方式（D1e 的 runner 種類）。 */
  runner: Id,
  /** 每個掛載的 MCP namespace 有幾個工具；主 MCP server 還沒起來時是 {}。 */
  namespaces: z.record(Slug, Count),
  /** 要不要示範碼（ROY-784）：none＝GC_API_OPEN=1 或 GC_API_NO_CODE=1，前端就藏起示範碼欄位。舊後端沒有這欄。
   * mock（contracts/mock/handler.ts）不查示範碼，所以範例檔 fixtures/health/ok.json 照實回 none；
   * 範例檔不代表真後端的預設（真後端沒設開關時回 code）。 */
  auth: z.enum(["code", "none"]).optional(),
});

export const schemas = { Health };

export const contractNames = { health: "Health" };

export const endpoints: Endpoint[] = [
  { method: "GET", path: "/api/health", status: 200, response: "Health", fixtures: ["ok.json"], note: "不用示範碼" },
];

export const fixtures: FixtureManifest = { "ok.json": "Health" };
