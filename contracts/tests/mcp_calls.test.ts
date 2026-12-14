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
