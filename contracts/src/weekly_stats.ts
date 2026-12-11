/**
 * 每週彙總（WeeklyStats）：GET /api/users/{user_id}/weekly，也是 MCP session_weekly_stats 的回傳。
 * 週一開始；sessions＝訓練次數（同一天算一次），sets＝組數（影片數）。沒有資料回 weeks: []。
 * 指標鍵跟 D13 的指標名一致（tempo_eccentric_sec、lr_diff_deg），值是當週每一下的平均，沒有就 null。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Count, IsoDate, Seconds, Slug } from "./common.ts";
import { UserId } from "./user_profile.ts";

export const ErrorCount = z.strictObject({ rule_id: Slug, count: z.int().min(1) });

export const Week = z
  .strictObject({
    /** 那一週的週一。 */
    week_start: IsoDate,
    sessions: Count,
    sets: Count,
    reps: Count,
    /** 這週被標出最多次的規則（最多 3 個，多到少）。 */
    top_errors: z.array(ErrorCount).max(3),
    metrics: z.strictObject({
      /** 下放秒數（D13 tempo.py）。 */
      tempo_eccentric_sec: Seconds.nullable(),
      /** 左右差（度，D13 symmetry.py）；越小越對稱。 */
      lr_diff_deg: z.number().min(0).nullable(),
    }),
  })
  .superRefine((w, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    if (new Date(`${w.week_start}T00:00:00Z`).getUTCDay() !== 1) issue("week_start", "week_start 要是週一");
    if (w.sets < w.sessions) issue("sets", "sets 不能少於 sessions（一次訓練至少一組）");
    if (w.sessions === 0 && (w.sets > 0 || w.reps > 0)) issue("sessions", "沒有訓練的週，sets、reps 要是 0");
  });

export const WeeklyStats = z
  .strictObject({ user_id: UserId, weeks: z.array(Week) })
  .superRefine((s, ctx) => {
    const seen = new Set<string>();
    s.weeks.forEach((w, i) => {
      if (seen.has(w.week_start))
        ctx.addIssue({ code: "custom", path: ["weeks", i, "week_start"], message: `週 ${w.week_start} 重複` });
      seen.add(w.week_start);
      const prev = s.weeks[i - 1];
      if (prev && prev.week_start > w.week_start)
        ctx.addIssue({ code: "custom", path: ["weeks", i, "week_start"], message: "weeks 要舊到新排" });
    });
  });

export const schemas = { WeeklyStats };

export const contractNames = { weekly_stats: "WeeklyStats" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/users/{user_id}/weekly",
    status: 200,
    response: "WeeklyStats",
    fixtures: ["demo_novice.json", "demo_injured.json", "demo_advanced.json", "empty.json"],
    note: "舊到新；沒有資料回 weeks: []，不回 404",
  },
];

export const fixtures: FixtureManifest = {
  "demo_novice.json": "WeeklyStats",
  "demo_injured.json": "WeeklyStats",
  "demo_advanced.json": "WeeklyStats",
  "empty.json": "WeeklyStats",
  "invalid/same_week_twice.json": { schema: "WeeklyStats", expect: "週 2026-11-30 重複" },
  // 票面草稿的欄名（avg_eccentric_sec、symmetry）不收：指標名跟 Session 的 metrics_meta 同名（審查 r1 必修 3）
  "invalid/ticket_metric_names.json": {
    schema: "WeeklyStats",
    expect: '$.weeks[0].metrics: Unrecognized keys: "avg_eccentric_sec", "symmetry"',
  },
};
