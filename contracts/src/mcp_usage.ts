/**
 * 一個工作用到的 MCP 呼叫（McpUsage，ROY-762）：GET /api/jobs/{job_id}/mcp。報告頁「細節」的 MCP 小表用。
 * 後端讀 D1a 的稽核檔 runs/mcp_audit.jsonl（mcp/middleware/audit.py），取這個 job_id 的列，依 namespace 分組。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Count, Id, Ms, Slug } from "./common.ts";

/** 一個 namespace 這次被呼叫幾次、失敗幾次、加起來花幾毫秒。沒用到的 namespace 也列，三個數都是 0。 */
export const McpNamespaceUsage = z
  .strictObject({
    namespace: Slug,
    calls: Count,
    /** 稽核 ok 不是 true 的次數（工具回 is_error 或丟例外）。 */
    failed: Count,
    ms: Ms,
  })
  .superRefine((n, ctx) => {
    if (n.failed > n.calls) ctx.addIssue({ code: "custom", path: ["failed"], message: "failed 不能大於 calls" });
    if (n.calls === 0 && n.ms !== 0) ctx.addIssue({ code: "custom", path: ["ms"], message: "calls 是 0 時 ms 要是 0" });
  });

/**
 * namespaces：主 MCP server 掛的全部 namespace 都列（目前 7 個，照分析流程：vision、standards、judge、verifier、
 * profile、session、coach），稽核裡出現、不在清單的接在後面（對不到掛載的記 unknown）。不重複。
 */
export const McpUsage = z
  .strictObject({
    job_id: Id,
    namespaces: z.array(McpNamespaceUsage).min(1),
  })
  .superRefine((u, ctx) => {
    const seen = new Set<string>();
    u.namespaces.forEach((n, i) => {
      if (seen.has(n.namespace))
        ctx.addIssue({ code: "custom", path: ["namespaces", i, "namespace"], message: `namespace ${n.namespace} 重複` });
      seen.add(n.namespace);
    });
  });

export const schemas = { McpUsage };

export const contractNames = { mcp_usage: "McpUsage" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/jobs/{job_id}/mcp",
    status: 200,
    response: "McpUsage",
    fixtures: ["done.json"],
    note: "這個工作的 MCP 呼叫依 namespace 分組；沒用到的 namespace 列 0；沒有這個工作回 404 not_found",
  },
];

export const fixtures: FixtureManifest = {
  "done.json": "McpUsage",
  "invalid/failed_more_than_calls.json": { schema: "McpUsage", expect: "failed 不能大於 calls" },
  "invalid/duplicate_namespace.json": { schema: "McpUsage", expect: "namespace judge 重複" },
};
