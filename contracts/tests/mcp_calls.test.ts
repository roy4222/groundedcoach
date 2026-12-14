/**
 * ROY-795 流程紀錄（McpCalls）的決策模型那一列：模型逾時那一下沒有模型（model 是 null）也要收；空字串照舊擋。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { formatIssues, parse } from "../scripts/lib.ts";
import { McpCalls } from "../src/mcp_calls.ts";

const ROOT = join(import.meta.dirname, "..");
const load = (f: string): any => JSON.parse(readFileSync(join(ROOT, "fixtures", "mcp_calls", f), "utf8"));
const reasons = (data: unknown): string[] => {
  const r = parse(McpCalls, data);
  return r.success ? [] : formatIssues(r.error);
};

test("模型逾時那一下：model 是 null、outcome 是 timeout 的範例過；model 是空字串照舊擋", () => {
  const live = load("live_timeout.json");
  assert.deepEqual(reasons(live), []);
  assert.deepEqual(
    live.judge.map((j: any) => [j.rep, j.model, j.outcome]),
    [
      [1, "google/gemini-decision-1-20261111", "ok"],
      [2, null, "timeout"],
    ],
  );
  const empty = { ...live, judge: live.judge.map((j: any) => ({ ...j, model: j.model ?? "" })) };
  assert.ok(reasons(empty).some((r) => r.includes("$.judge[1].model")), reasons(empty).join("\n"));
  assert.deepEqual(reasons(load("done.json")), [], "一般工作的範例照舊過");
});

test("ROY-798：judge 那一列可以帶 question_ids（這一下實際問模型的題，optional）；舊紀錄沒有也過；空字串、不是陣列、null 擋", () => {
  const live = load("live_timeout.json");
  assert.deepEqual(reasons(live), []);
  // 這個視角只問 upper_arm_swing、torso_swing；第 2 下逾時，elbow_flare 沒問：不在 question_ids，但每題的回答裡有
  assert.deepEqual(
    live.judge.map((j: any) => j.question_ids),
    [
      ["upper_arm_swing", "torso_swing"],
      ["upper_arm_swing", "torso_swing"],
    ],
  );
  assert.ok(live.judge[1].answers.some((a: any) => a.question_id === "elbow_flare"));
  const old = load("done.json");
  assert.ok(old.judge.every((j: any) => !("question_ids" in j)), "done.json 是舊紀錄的樣子：沒有 question_ids");
  assert.deepEqual(reasons(old), []);
  const none = { ...live, judge: live.judge.map((j: any) => ({ ...j, question_ids: [] })) };
  assert.deepEqual(reasons(none), [], "整下都不問（view_not_supported）是空陣列");
  for (const bad of [[""], "torso_swing", null]) {
    const r = reasons({ ...live, judge: live.judge.map((j: any) => ({ ...j, question_ids: bad })) });
    assert.ok(r.some((x) => x.includes("$.judge[0].question_ids")), `${JSON.stringify(bad)}: ${r.join("\n")}`);
  }
});
