/**
 * 休息建議（RestAdvice）：GET /api/sessions/{session_id}/rest，也是 MCP session_rest_advice 的回傳。
 * 每個建議都要帶依據（basis）：程度、這組的速度流失、門檻來源。休息秒數怎麼算是 B 區塊（D5a3）的事。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, HttpUrl, Id, LocalizedText, ValueStatus } from "./common.ts";
import { Level } from "./user_profile.ts";

export const RestBasis = z
  .strictObject({
    level: Level,
    /** 這組的速度流失（D13 fatigue.py 的 velocity_loss_pct）；算不出來填 null。 */
    velocity_loss_pct: z.number().nullable(),
    value_status: ValueStatus,
    /** value_status 是 source 時一定要有出處網址；提案值可以是 null。 */
    source: HttpUrl.nullable(),
  })
  .refine((b) => b.value_status !== "source" || b.source !== null, {
    path: ["source"],
    message: "value_status 是 source 時要有出處網址",
  });

export const RestAdvice = z.strictObject({
  session_id: Id,
  seconds: z.int().min(0).max(600),
  basis: RestBasis,
  reason: LocalizedText,
});

export const schemas = { RestAdvice };

export const contractNames = { rest_advice: "RestAdvice" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/sessions/{session_id}/rest",
    status: 200,
    response: "RestAdvice",
    fixtures: ["bicep_curl.json", "no_velocity.json"],
  },
];

export const fixtures: FixtureManifest = {
  "bicep_curl.json": "RestAdvice",
  "no_velocity.json": "RestAdvice",
  "invalid/without_basis.json": { schema: "RestAdvice", expect: "$.basis: 缺少必填鍵" },
};
