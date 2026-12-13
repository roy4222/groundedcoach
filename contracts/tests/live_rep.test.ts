/**
 * ROY-781 即時頁每一下（POST /api/live/reps）的合約：錯誤代碼和代碼表一致、api.md 有寫、範例過、壞輸入擋得下。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { formatIssues, parse } from "../scripts/lib.ts";
import { ERROR_CODES } from "../src/errors.ts";
import { LIVE_REP_ERRORS, LIVE_REP_LIMITS, LiveRepMeta, LiveRepResult } from "../src/live_rep.ts";

const ROOT = join(import.meta.dirname, "..");
const load = (f: string): any => JSON.parse(readFileSync(join(ROOT, "fixtures", "live_rep", f), "utf8"));
const reasons = (schema: any, data: unknown): string[] => {
  const r = parse(schema, data);
  return r.success ? [] : formatIssues(r.error);
};

test("每個錯誤代碼都在 errors.ts，狀態碼一樣，api.md 第 8 節都有寫", () => {
  const table: Record<string, { status: number | null }> = ERROR_CODES;
  const api = readFileSync(join(ROOT, "api.md"), "utf8");
  const section = api.slice(api.indexOf("## 8. 即時頁每一下"));
  for (const e of LIVE_REP_ERRORS) {
    assert.equal(table[e.code]?.status, e.status, `${e.status} ${e.code}`);
    assert.ok(section.includes(`${e.status} \`${e.code}\``), `api.md 第 8 節沒寫 ${e.status} ${e.code}`);
  }
});

test("meta：範例過；rep 超過上限、set_key 不是 UUID、多欄位、沒有規則都擋", () => {
  const meta = load("meta_bicep_curl.json");
  assert.deepEqual(reasons(LiveRepMeta, meta), []);
  assert.deepEqual(reasons(LiveRepMeta, { ...meta, view: undefined }), [], "view 選填");
  assert.deepEqual(reasons(LiveRepMeta, { ...meta, set_key: meta.set_key.toUpperCase() }), [], "大寫也收");
  const bad: [object, string][] = [
    [{ ...meta, rep: LIVE_REP_LIMITS.max_rep + 1 }, "$.rep"],
    [{ ...meta, set_key: "set-1" }, "$.set_key"],
    [{ ...meta, user_id: "x" }, "user_id"],
    [{ ...meta, rules: [] }, "$.rules"],
    [{ ...meta, rules: [{ ...meta.rules[0], threshold: 35 }] }, "threshold"],
  ];
  for (const [data, needle] of bad) assert.ok(reasons(LiveRepMeta, data).some((x) => x.includes(needle)), needle);
});

test("回應：真模型和模型逾時的範例都過；回應的 set_key 要是小寫；檢查列的第幾下要對", () => {
  for (const f of ["result_jev.json", "result_model_timeout.json"]) assert.deepEqual(reasons(LiveRepResult, load(f)), [], f);
  const r = load("result_jev.json");
  assert.ok(reasons(LiveRepResult, { ...r, set_key: r.set_key.toUpperCase() }).some((x) => x.startsWith("$.set_key")));
  assert.ok(reasons(LiveRepResult, { ...r, rep: r.rep + 1 }).some((x) => x.includes("$.checks[0].rep")));
  assert.ok(reasons(LiveRepResult, { ...r, rule_source: "backend" }).some((x) => x.startsWith("$.rule_source")));
});
