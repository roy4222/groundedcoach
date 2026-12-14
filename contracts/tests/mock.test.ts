/**
 * ROY-650 步驟 3：mockFetch 回的東西本身要合合約（工作進度每個時間點都驗），錯誤照 src/errors.ts，api.md 的代碼表沒漂移。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { ErrorResponse } from "../src/common.ts";
import { ERROR_CODES } from "../src/errors.ts";
import { JobStatus, ProgressEventList } from "../src/job.ts";
import { McpCalls } from "../src/mcp_calls.ts";
import { makeJobId, mockFetch } from "../mock/handler.ts";
import { FIXTURES, formatIssues, loadConcepts, parse, readJson, ROOT } from "../scripts/lib.ts";

const modules = Object.fromEntries((await loadConcepts()).map((c) => [c.name, c]));
const T0 = Date.parse("2026-12-11T01:00:00Z");
const hostAt = (now: number) => ({
  modules,
  loadFixture: (c: string, f: string) => readJson(join(FIXTURES, c, f)),
  loadAsset: () => new Uint8Array(100).map((_, i) => i),
  now: () => now,
});
const get = (path: string, now = T0, init?: RequestInit) => mockFetch(new Request(`http://mock${path}`, init), hostAt(now));
const ok = (schema: any, data: unknown, what: string) => {
  const r = parse(schema, data);
  assert.ok(r.success, `${what}\n${r.success ? "" : formatIssues(r.error).join("\n")}`);
};

for (const failed of [false, true])
  test(`工作進度（${failed ? "失敗" : "成功"}）：每個時間點的 JobStatus 與事件都合合約，最後 ${failed ? "failed" : "done"}`, async () => {
    const id = makeJobId(T0, failed);
    const seen = new Set<string>();
    let lastSeq = 0;
    for (let t = 0; t <= 12_000; t += 250) {
      const s: any = await (await get(`/api/jobs/${id}`, T0 + t)).json();
      ok(JobStatus, s, `t=${t}`);
      seen.add(s.state);
      const ev = (await (await get(`/api/jobs/${id}/events?after=${lastSeq}`, T0 + t)).json()) as any[];
      ok(ProgressEventList, ev, `events t=${t}`);
      if (ev.length) {
        assert.equal(ev[0].seq, lastSeq + 1, "after 之後的事件要接著上次的 seq");
        lastSeq = ev.at(-1).seq;
      }
    }
    assert.deepEqual([...seen], ["queued", "running", failed ? "failed" : "done"]);
  });

test("上傳：隨便一個檔＋exercise 就 202；少欄位 400；user_id 有斜線 400；超過上限 413", async () => {
  const form = (f: Record<string, string | Blob>) => {
    const d = new FormData();
    for (const [k, v] of Object.entries(f)) d.set(k, v);
    return { method: "POST", body: d };
  };
  const r = await get("/api/jobs", T0, form({ video: new Blob(["x"]), exercise: "bicep_curl" }));
  assert.equal(r.status, 202);
  assert.match(((await r.json()) as any).job_id, /^mock-/);
  const cases: [Record<string, string | Blob>, number, string][] = [
    [{ exercise: "bicep_curl" }, 400, "bad_request"],
    [{ video: new Blob(["x"]), exercise: "bicep_curl", user_id: "a/b" }, 400, "bad_request"],
    [{ video: new Blob([new Uint8Array(95_000_001)]), exercise: "bicep_curl" }, 413, "too_large"],
  ];
  for (const [f, status, code] of cases) {
    const res = await get("/api/jobs", T0, form(f));
    const body: any = await res.json();
    assert.deepEqual([res.status, body.error.code], [status, code]);
    ok(ErrorResponse, body, code);
  }
});

test("錯誤：未知路徑 404、方法不對 405、不存在的動作 404、帶錯的守門標頭 401、情境＝錯誤代碼", async () => {
  const cases: [string, RequestInit | undefined, number, string][] = [
    ["/api/nope", undefined, 404, "not_found"],
    ["/api/limits", { method: "POST" }, 405, "method_not_allowed"],
    ["/api/exercises/squat_jump/standards", undefined, 404, "not_found"],
    ["/api/limits", { headers: { authorization: "Token abc" } }, 401, "unauthorized"],
    ["/api/limits?scenario=rate_limited", undefined, 429, "rate_limited"],
    ["/api/jobs/x/events?after=-1", undefined, 400, "bad_request"],
  ];
  for (const [path, init, status, code] of cases) {
    const res = await get(path, T0, init);
    assert.deepEqual([res.status, ((await res.json()) as any).error.code], [status, code], path);
  }
  assert.equal((await get("/api/health?scenario=unauthorized")).status, 200, "health 不用示範碼");
});

test("health 照實回 auth：mock 沒帶示範碼也放行，所以回 none，前端才不顯示示範碼欄位（ROY-784）", async () => {
  assert.equal((await get("/api/limits")).status, 200, "沒帶 Authorization 也放行");
  assert.equal(((await (await get("/api/health")).json()) as any).auth, "none");
});

test("情境：沒填背景的使用者回預設、空資料回空陣列、no_video、one_exercise、unreachable", async () => {
  const p: any = await (await get("/api/users/abc-123/profile")).json();
  assert.deepEqual([p.user_id, p.is_default], ["abc-123", true]);
  const h: any = await (await get("/api/users/abc-123/sessions")).json();
  assert.deepEqual([h.user_id, h.sessions], ["abc-123", []]);
  assert.deepEqual(((await (await get("/api/users/demo_novice/weekly?scenario=empty")).json()) as any).weeks, []);
  const s: any = await (await get("/api/sessions/s1?scenario=no_video")).json();
  assert.equal(s.media.video_url, null);
  assert.equal((await get("/api/sessions/s1/video?scenario=no_video")).status, 404);
  const c: any = await (await get("/api/exercises?scenario=one_exercise")).json();
  assert.deepEqual(c.exercises.map((e: any) => e.id), ["bicep_curl"]);
  const u = await get("/api/health?scenario=unreachable");
  assert.equal(u.status, 502);
  assert.match(u.headers.get("content-type") ?? "", /text\/html/);
});

test("影片支援 Range（206）；PUT 背景的 body 不合格回 400，合格回存好的背景", async () => {
  const r = await get("/api/sessions/s1/video", T0, { headers: { range: "bytes=10-19" } });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-range"), "bytes 10-19/100");
  assert.deepEqual([...new Uint8Array(await r.arrayBuffer())], [10, 11, 12, 13, 14, 15, 16, 17, 18, 19]);
  const put = (body: unknown) =>
    get("/api/users/abc-123/profile", T0, { method: "PUT", body: JSON.stringify(body), headers: { "content-type": "application/json" } });
  const update = readJson(join(FIXTURES, "user_profile/update_example.json")) as any;
  const bad = await put({ ...update, height_cm: 0 });
  assert.deepEqual([bad.status, ((await bad.json()) as any).error.code], [400, "bad_request"]);
  const saved: any = await (await put(update)).json();
  assert.deepEqual([saved.user_id, saved.is_default, saved.level], ["abc-123", false, update.level]);
});

test("api.md 的錯誤代碼表和 src/errors.ts 一樣（不漂移）", () => {
  const md = readFileSync(join(ROOT, "api.md"), "utf8");
  const rows = [...md.matchAll(/^\| `([a-z_]+)` \| (\d+|—) \|/gm)].map((m) => [m[1], m[2] === "—" ? null : Number(m[2])]);
  assert.deepEqual(rows, Object.entries(ERROR_CODES).map(([k, v]) => [k, v.status]));
  for (const code of ["bad_request", "not_found"]) assert.ok(code in ERROR_CODES, `PM 12/11：${code} 要在表裡`);
});

test("自查補的守門：路徑參數的 % 跳脫壞掉回 400 不當掉；情境名是 toString 這類內建屬性時照常回範例", async () => {
  const bad = await get("/api/users/%E0/profile");
  assert.deepEqual([bad.status, ((await bad.json()) as any).error.code], [400, "bad_request"]);
  for (const s of ["toString", "constructor", "__proto__"]) {
    const r = await get(`/api/limits?scenario=${s}`);
    assert.equal(r.status, 200, `scenario=${s}`);
  }
});

test("流程紀錄（ROY-789）：job_id 是 other 回不屬於任何工作的範例（profile_save，最新的在前）；一般工作照舊回 done.json", async () => {
  const r = await get("/api/jobs/other/mcp/calls");
  assert.equal(r.status, 200);
  const other: any = await r.json();
  ok(McpCalls, other, "other");
  assert.equal(other.job_id, "other");
  assert.ok(other.calls.length > 0 && other.calls.every((c: any) => c.name === "profile_save" && c.t_ms === null));
  const ts = other.calls.map((c: any) => Date.parse(c.ts));
  assert.deepEqual(ts, [...ts].sort((a, b) => b - a), "最新的在前");
  const job: any = await (await get("/api/jobs/job_20261213134027_0e1e44f3/mcp/calls")).json();
  ok(McpCalls, job, "job");
  assert.equal(job.calls.length, 19);
  assert.equal(job.job_id, "job_20261213134027_0e1e44f3");
});
