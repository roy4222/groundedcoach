/**
 * 個人化設定（Policy）：由背景推出「報幾個錯、口吻、注意事項、休息倍率」。沒有 HTTP 端點；
 * MCP 的 profile_get_policy 回這個格式（contracts/mcp/profile.json 的 returns: policy）。
 * 不放任何規則門檻：背景不改門檻（12/10 晚的決定）。怎麼推出這些值是 D5a3 的事，這裡只定形狀。
 */
import { z } from "zod";
import { type FixtureManifest, Slug, Str, ValueStatus } from "./common.ts";
import { Joint } from "./standards.ts";
import { Level, UserId } from "./user_profile.ts";

/** 報告裡要報到哪個嚴重度以上。 */
export const Severity = z.enum(["low", "medium", "high"]);

export const Caution = z.strictObject({
  text: Str.min(1),
  /** 這條注意事項從背景的哪裡來，例 `injury:shoulder`、`level:beginner`、`default`。 */
  basis: Str.regex(/^(?:default|(?:injury|level|frequency):[a-z0-9_]+)$/, {
    error: "basis 要是 default 或 injury:／level:／frequency:<值>",
  }),
});

export const Policy = z.strictObject({
  user_id: UserId,
  exercise: Slug,
  level: Level,
  /** 一次最多報幾個要改的地方；和 C1 報告的 policy.max_to_fix 同名、同上限（最多 3），值照抄進報告。 */
  max_to_fix: z.int().min(1).max(3),
  tone: z.enum(["plain", "standard", "technical"]),
  report_min_severity: Severity,
  /** 這些關節的問題一律往上報（例：有肩傷 → shoulder）。 */
  escalate_joints: z.array(Joint),
  cautions: z.array(Caution),
  rest_multiplier: z.number().min(0.5).max(2),
  /** 沒填背景、用預設值推出來時是 true。 */
  fallback: z.boolean(),
  /** 目前都是 proposed（提案值）。 */
  value_status: ValueStatus,
});

export const schemas = { Policy };

export const contractNames = { policy: "Policy" };

export const fixtures: FixtureManifest = {
  "demo_novice.json": "Policy",
  "demo_injured.json": "Policy",
  "demo_advanced.json": "Policy",
  "invalid/with_rule_threshold.json": { schema: "Policy", expect: 'Unrecognized key: "upper_arm_swing_deg"' },
  "invalid/max_to_fix_over_report.json": { schema: "Policy", expect: "$.max_to_fix: Too big" },
};
