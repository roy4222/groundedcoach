/**
 * ROY-781 即時頁每一下（POST /api/live/reps）的合約：錯誤代碼和代碼表一致、api.md 有寫、範例過、壞輸入擋得下。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { formatIssues, parse } from "../scripts/lib.ts";
import { ERROR_CODES } from "../src/errors.ts";
import { LIVE_REP_ERRORS, LIVE_REP_LIMITS, LiveRepMeta, LiveRepPeak, LiveRepResult } from "../src/live_rep.ts";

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

test("meta 的 phase（ROY-796）：peak 可以不帶 rules；final 和不給 phase 一定要有；phase 只收 peak、final", () => {
  const meta = load("meta_bicep_curl.json");
  const peak = load("meta_peak.json");
  const final = load("meta_final.json");
  assert.equal(peak.rules, undefined, "範例的 peak 不帶 rules");
  for (const [name, data] of [
    ["peak 範例", peak],
    ["final 範例", final],
    ["peak 帶空陣列", { ...peak, rules: [] }],
    ["peak 帶目前知道的幾條", { ...peak, rules: meta.rules.slice(0, 1) }],
    ["不給 phase（舊前端）", meta],
  ] as const)
    assert.deepEqual(reasons(LiveRepMeta, data), [], name);
  const bad: [object, string][] = [
    [{ ...final, rules: undefined }, "$.rules"],
    [{ ...final, rules: [] }, "$.rules"],
    [{ ...meta, rules: undefined }, "$.rules"],
    [{ ...peak, phase: "middle" }, "$.phase"],
    [{ ...peak, phase: null }, "$.phase"],
    [{ ...peak, rules: [meta.rules[0], meta.rules[0]] }, "重複"],
    [{ ...peak, rules: Array(LIVE_REP_LIMITS.max_rules + 1).fill(meta.rules[0]) }, "$.rules"],
  ];
  for (const [data, needle] of bad) assert.ok(reasons(LiveRepMeta, data).some((x) => x.includes(needle)), needle);
});

test("peak 的回應（LiveRepPeak）：範例過；沒有 checks、phase 一定是 peak、set_key 小寫、模型摘要照 LiveRepModel", () => {
  const p = load("peak_jev.json");
  assert.deepEqual(reasons(LiveRepPeak, p), []);
  assert.ok(reasons(LiveRepPeak, { ...p, checks: [] }).some((x) => x.includes("checks")));
  assert.ok(reasons(LiveRepPeak, { ...p, phase: "final" }).some((x) => x.startsWith("$.phase")));
  assert.ok(reasons(LiveRepPeak, { ...p, set_key: p.set_key.toUpperCase() }).some((x) => x.startsWith("$.set_key")));
  assert.ok(reasons(LiveRepPeak, { ...p, model: { ...p.model, reason: "timeout" } }).some((x) => x.startsWith("$.model.reason")));
  assert.ok(reasons(LiveRepPeak, { ...p, timing: { ...p.timing, verifier_ms: 1 } }).some((x) => x.includes("verifier_ms")));
  assert.equal(LIVE_REP_LIMITS.peak_ttl_s, 60, "和後端 live_reps.PEAK_TTL_S 一樣");
});

test("回應：真模型和模型逾時的範例都過；回應的 set_key 要是小寫；檢查列的第幾下要對", () => {
  for (const f of ["result_jev.json", "result_model_timeout.json", "result_final_no_peak.json"])
    assert.deepEqual(reasons(LiveRepResult, load(f)), [], f);
  assert.equal(load("result_final_no_peak.json").model.reason, "no_peak");
  const r = load("result_jev.json");
  assert.ok(reasons(LiveRepResult, { ...r, set_key: r.set_key.toUpperCase() }).some((x) => x.startsWith("$.set_key")));
  assert.ok(reasons(LiveRepResult, { ...r, rep: r.rep + 1 }).some((x) => x.includes("$.checks[0].rep")));
  assert.ok(reasons(LiveRepResult, { ...r, rule_source: "backend" }).some((x) => x.startsWith("$.rule_source")));
});
