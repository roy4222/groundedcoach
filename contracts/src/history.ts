/**
 * 訓練紀錄（History）：GET /api/users/{user_id}/sessions，也是 MCP session_list 的回傳。
 * 一支影片＝一組（一個 session）；同一天的多組＝一次訓練。沒有資料的使用者回空陣列，不回 404。
 * 紀錄怎麼存、怎麼算是 B 區塊（D5b1）的事，這裡只定形狀。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Count, DateTime, Id, IsoDate, Slug } from "./common.ts";
import { UserId } from "./user_profile.ts";

export const HistoryItem = z.strictObject({
  session_id: Id,
  created_at: DateTime,
  /** 訓練日（使用者當地日期）；同一天的多組算一次訓練。 */
  workout_date: IsoDate,
  exercise: Slug,
  /** 這是當天這個動作的第幾組（從 1 起）。 */
  set_index: z.int().min(1),
  reps_counted: Count,
  /** 這一組被標出最多次的規則 id（最多 3 個，多到少）。 */
  top_errors: z.array(Slug).max(3),
  /** 報告寫好了沒（false：還在跑或失敗）。 */
  report_available: z.boolean(),
});

export const History = z
  .strictObject({ user_id: UserId, sessions: z.array(HistoryItem) })
  .superRefine((h, ctx) => {
    const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path, message });
    const ids = new Set<string>();
    const sets = new Set<string>();
    h.sessions.forEach((s, i) => {
      if (ids.has(s.session_id)) issue(["sessions", i, "session_id"], `session ${s.session_id} 重複`);
      ids.add(s.session_id);
      const k = `${s.workout_date}/${s.exercise}/${s.set_index}`;
      if (sets.has(k)) issue(["sessions", i, "set_index"], `${s.workout_date} 的 ${s.exercise} 第 ${s.set_index} 組重複`);
      sets.add(k);
      const prev = h.sessions[i - 1];
      if (prev && Date.parse(prev.created_at) < Date.parse(s.created_at))
        issue(["sessions", i, "created_at"], "sessions 要新到舊排");
    });
  });

export const schemas = { History };

export const contractNames = { history: "History" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/users/{user_id}/sessions",
    status: 200,
    response: "History",
    fixtures: ["demo_novice.json", "demo_injured.json", "demo_advanced.json", "empty.json"],
    note: "新到舊；沒有資料回 sessions: []，不回 404",
  },
];

export const fixtures: FixtureManifest = {
  "demo_novice.json": "History",
  "demo_injured.json": "History",
  "demo_advanced.json": "History",
  "empty.json": "History",
  "invalid/negative_reps.json": { schema: "History", expect: "$.sessions[1].reps_counted: Too small" },
};
