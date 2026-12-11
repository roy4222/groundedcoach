/**
 * job＝done 時各站的狀態（PM 代 Boss 12/11 定，見 ROY-682 留言）：
 * 不能有 running／pending 的站；失敗的非必要站記 failed、完成記 done、跳過記 skipped。
 * D1d 的規則：只有 required 的站 failed／timeout 才讓 job 變 failed，非必要站失敗時 job 仍是 done。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { JobStatus } from "../src/job.ts";
import { formatIssues, parse } from "../scripts/lib.ts";

const FIX = join(import.meta.dirname, "..", "fixtures");
const load = (rel: string): any => JSON.parse(readFileSync(join(FIX, rel), "utf8"));
const RULE = "done 時不能有 running 或 pending 的站";

/** 把 done.json 的某一站改成指定狀態，其他欄位照該狀態的規則補齊。 */
function withStage(id: string, state: "pending" | "running" | "failed" | "skipped") {
  const job = load("job/done.json");
  const s = job.stages.find((x: any) => x.id === id);
  assert.ok(s, `done.json 沒有 ${id} 這一站`);
  s.state = state;
  if (state === "pending") Object.assign(s, { started_at: null, ms: null, tool_calls: [] });
  if (state === "running") s.ms = null;
  if (state === "failed") s.error = { code: "timeout", message: `${id} step exceeded 120 s` };
  if (state === "skipped") Object.assign(s, { ms: null, tool_calls: [] });
  return job;
}

/** 站在 stages 裡的位置（C1 之後可能加站，不寫死）。 */
const at = (job: any, id: string) => `$.stages[${job.stages.findIndex((s: any) => s.id === id)}].state`;

function assertBlocked(job: unknown, path: string) {
  const r = parse(JobStatus, job);
  assert.equal(r.success, false, "應該被擋");
  const issues = formatIssues(r.error!);
  assert.ok(issues.some((x) => x === `${path}: ${RULE}`), issues.join("\n"));
}

test("範例 done_optional_failed.json：非必要站 verify 失敗、job 仍是 done，要過", () => {
  const job = load("job/done_optional_failed.json");
  assert.equal(job.state, "done");
  assert.deepEqual(
    job.stages.filter((s: any) => s.state === "failed").map((s: any) => [s.id, s.error.code]),
    [["verify", "internal"]],
  );
  const r = parse(JobStatus, job);
  assert.equal(r.success, true, r.success ? "" : formatIssues(r.error).join("\n"));
});

test("done 時 done／failed／skipped 混在一起都過", () => {
  const job = withStage("verify", "failed");
  const skip = withStage("judge", "skipped").stages.find((s: any) => s.id === "judge");
  job.stages = job.stages.map((s: any) => (s.id === "judge" ? skip : s));
  assert.deepEqual(new Set(job.stages.map((s: any) => s.state)), new Set(["done", "failed", "skipped"]));
  const r = parse(JobStatus, job);
  assert.equal(r.success, true, r.success ? "" : formatIssues(r.error).join("\n"));
});

test("壞例子：done 時有 pending 的站 → 擋，指出是第幾站", () => {
  const job = withStage("persist", "pending");
  assertBlocked(job, at(job, "persist"));
});

test("壞例子：done 時有 running 的站 → 擋，指出是第幾站", () => {
  const job = withStage("count", "running");
  assertBlocked(job, at(job, "count"));
});

test("壞例子範例檔 done_with_running_stage.json、done_with_pending_stage.json 都被擋", () => {
  const running = load("job/invalid/done_with_running_stage.json");
  assertBlocked(running, at(running, "count"));
  const pending = load("job/invalid/done_with_pending_stage.json");
  assertBlocked(pending, at(pending, "persist"));
});
