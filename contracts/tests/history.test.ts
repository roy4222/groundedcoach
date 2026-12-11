/**
 * ROY-650 步驟 2：紀錄、每週、休息、上傳限制。
 * 每週彙總要能從紀錄算回來（兩份範例檔互相對帳），空資料回空陣列。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { History } from "../src/history.ts";
import { CLOUDFLARE_MAX_BYTES, Limits, MULTIPART_MARGIN_BYTES } from "../src/limits.ts";
import { RestAdvice } from "../src/rest_advice.ts";
import { DEMO_USERS } from "../src/user_profile.ts";
import { WeeklyStats } from "../src/weekly_stats.ts";
import { formatIssues, parse } from "../scripts/lib.ts";

const FIX = join(import.meta.dirname, "..", "fixtures");
const load = (rel: string): any => JSON.parse(readFileSync(join(FIX, rel), "utf8"));
const reasons = (schema: any, data: unknown) => formatIssues(parse(schema, data).error!);

/** 週一（UTC 日期運算，只用在 YYYY-MM-DD）。 */
const mondayOf = (d: string) => {
  const t = new Date(`${d}T00:00:00Z`);
  t.setUTCDate(t.getUTCDate() - ((t.getUTCDay() + 6) % 7));
  return t.toISOString().slice(0, 10);
};

test("三位示範使用者各有 4 週；每週的次數、組數、下數、常見錯誤都能從紀錄算回來", () => {
  for (const u of DEMO_USERS) {
    const h = load(`history/${u}.json`);
    const ws = load(`weekly_stats/${u}.json`);
    assert.equal(parse(History, h).success, true, u);
    assert.equal(parse(WeeklyStats, ws).success, true, u);
    assert.equal(ws.weeks.length, 4, u);
    for (const wk of ws.weeks) {
      const inWeek = h.sessions.filter((s: any) => mondayOf(s.workout_date) === wk.week_start);
      assert.equal(wk.sessions, new Set(inWeek.map((s: any) => s.workout_date)).size, `${u} ${wk.week_start} sessions`);
      assert.equal(wk.sets, inWeek.length, `${u} ${wk.week_start} sets`);
      assert.equal(wk.reps, inWeek.reduce((n: number, s: any) => n + s.reps_counted, 0), `${u} ${wk.week_start} reps`);
      for (const e of wk.top_errors)
        assert.equal(e.count, inWeek.filter((s: any) => s.top_errors.includes(e.rule_id)).length, `${u} ${e.rule_id}`);
    }
  }
});

test("沒有資料的使用者：紀錄與每週都回空陣列（不是 404）", () => {
  assert.deepEqual(load("history/empty.json").sessions, []);
  assert.deepEqual(load("weekly_stats/empty.json").weeks, []);
  assert.equal(parse(History, load("history/empty.json")).success, true);
  assert.equal(parse(WeeklyStats, load("weekly_stats/empty.json")).success, true);
});

// D13（ROY-671）的指標名：rep_metrics/tempo.py、rep_metrics/symmetry.py
test("每週指標的鍵跟 D13 的指標名一致，也都是 Session metrics_meta 的鍵（審查 r1 必修 3）", () => {
  const keys = Object.keys(load("weekly_stats/demo_novice.json").weeks[0].metrics);
  assert.deepEqual(keys, ["tempo_eccentric_sec", "lr_diff_deg"]);
  const sessionKeys = load("session/bicep_curl.json").metrics_meta.map((m: any) => m.key);
  for (const k of keys) assert.ok(sessionKeys.includes(k), `${k} 不在 Session 的 metrics_meta`);
});

test("week_start 不是週一、同一週兩次、sets 少於 sessions 都擋", () => {
  const ws = load("weekly_stats/demo_injured.json");
  const notMonday = structuredClone(ws);
  notMonday.weeks[0].week_start = "2026-11-17";
  assert.ok(reasons(WeeklyStats, notMonday).some((x) => x.includes("week_start 要是週一")));
  const fewer = structuredClone(ws);
  fewer.weeks[0].sets = 1;
  assert.ok(reasons(WeeklyStats, fewer).some((x) => x.includes("sets 不能少於 sessions")));
  assert.ok(reasons(WeeklyStats, load("weekly_stats/invalid/same_week_twice.json")).some((x) => x.includes("重複")));
});

test("紀錄：次數是負數擋；同一天同動作的第幾組重複擋；要新到舊排", () => {
  assert.ok(reasons(History, load("history/invalid/negative_reps.json")).some((x) => x.includes("reps_counted: Too small")));
  const h = load("history/demo_injured.json");
  const dup = structuredClone(h);
  dup.sessions[1].set_index = dup.sessions[0].set_index;
  dup.sessions[1].workout_date = dup.sessions[0].workout_date;
  assert.ok(reasons(History, dup).some((x) => x.includes("組重複")));
  const rev = structuredClone(h);
  rev.sessions.reverse();
  assert.ok(reasons(History, rev).some((x) => x.includes("新到舊")));
});

test("休息建議：一定要有依據；value_status 是 source 時要有出處網址", () => {
  assert.ok(reasons(RestAdvice, load("rest_advice/invalid/without_basis.json")).some((x) => x.startsWith("$.basis: 缺少必填鍵")));
  const r = load("rest_advice/bicep_curl.json");
  r.basis.value_status = "source";
  assert.ok(reasons(RestAdvice, r).some((x) => x.includes("要有出處網址")));
  r.basis.source = "https://example.org/rest-guideline";
  assert.equal(parse(RestAdvice, r).success, true);
});

test("上傳限制：mock 回 95 MB、60 秒；超過 Cloudflare 的 100 MB 就擋", () => {
  const l = load("limits/default.json");
  assert.deepEqual([l.max_bytes, l.max_duration_sec], [95_000_000, 60]);
  assert.ok(l.max_bytes < CLOUDFLARE_MAX_BYTES);
  assert.equal(parse(Limits, { ...l, max_bytes: CLOUDFLARE_MAX_BYTES }).success, false);
  // 檔案剛好卡在上限時，multipart 的表頭還要佔位：留 1 MB，貼著 100 MB 的值也要擋。
  assert.equal(parse(Limits, { ...l, max_bytes: CLOUDFLARE_MAX_BYTES - 1 }).success, false);
  assert.equal(parse(Limits, { ...l, max_bytes: CLOUDFLARE_MAX_BYTES - MULTIPART_MARGIN_BYTES }).success, true);
});
