/**
 * 步驟 2 的測試：期中每句 7 鍵與報告 5 鍵還在、五種報告範例各有它該有的樣子、決策模型結果範例過。
 * 期望值抄自期中 `src/groundedcoach/schema/coach.py`（獨立來源）。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { JudgeResult } from "../src/judge.ts";
import { Report, Sentence } from "../src/report.ts";
import { loadConcepts, parse } from "../scripts/lib.ts";

const FIX = join(import.meta.dirname, "..", "fixtures");
const load = (rel: string): any => JSON.parse(readFileSync(join(FIX, rel), "utf8"));
const REPORTS = ["all_verified", "with_rewritten", "with_undecidable", "with_system1", "rule_model_disagree"];

// schema/coach.py COACH_OUTPUT_FIELDS、CLAIM_FIELDS
const MIDTERM_REPORT = ["summary", "claims", "cannot_judge", "next_set_tip", "lang"];
const MIDTERM_CLAIM = ["id", "text", "type", "evidence", "rule_id", "joint", "required_view"];

test("每句：期中 7 鍵在最前面、順序不變", () => {
  assert.deepEqual(Object.keys(Sentence.shape).slice(0, 7), MIDTERM_CLAIM);
});

test("報告：期中 5 鍵在最前面、順序不變", () => {
  assert.deepEqual(Object.keys(Report.shape).slice(0, 5), MIDTERM_REPORT);
});

test("五份報告範例都過，而且不是空的", () => {
  for (const name of REPORTS) {
    const r = load(`report/${name}.json`);
    const res = parse(Report, r);
    assert.equal(res.success, true, `${name}: ${res.error?.message}`);
    assert.ok(r.claims.length >= 3, `${name} 句子太少`);
    assert.ok(r.reps.length >= 1 && r.reps.every((x: any) => x.checks.length >= 1), `${name} 檢查清單是空的`);
  }
});

test("五份報告範例各有它該有的樣子", () => {
  const status = (r: any) => r.claims.map((c: any) => c.verifier.status);
  assert.ok(status(load("report/all_verified.json")).every((s: string) => s === "verified"));
  assert.ok(status(load("report/with_rewritten.json")).includes("rewritten"));
  assert.ok(status(load("report/with_undecidable.json")).includes("undecidable"));
  const s1 = load("report/with_system1.json").system1;
  assert.ok(s1 && typeof s1.text === "string" && s1.error === null);
  assert.equal(load("report/all_verified.json").system1, null);
  const dis = load("report/rule_model_disagree.json");
  const rows = dis.reps.flatMap((r: any) => r.checks).filter((c: any) => c.rule_id === "trunk_swing");
  assert.ok(rows.length >= 3 && rows.every((c: any) => c.rule.flagged === true));
  assert.ok(rows.every((c: any) => c.model.verdict === "no" && c.cross_check.status === "disagree"));
  assert.ok(rows.every((c: any) => c.outcome === "undecidable"));
});

test("晃動無法判斷的兩份報告：摘要、下一組、重點規則都不再把晃動當確定的事（PR #20 審查 r1）", () => {
  for (const name of ["with_undecidable", "rule_model_disagree"]) {
    const r = load(`report/${name}.json`);
    assert.notEqual(r.sections.next_set.focus_rule_id, "trunk_swing", name);
    for (const text of [r.summary, r.next_set_tip]) assert.doesNotMatch(text, /torso|swing/i, `${name}: ${text}`);
    const next = r.claims.find((c: any) => c.id === r.sections.next_set.sentence_id);
    assert.notEqual(next.rule_id, "trunk_swing", name);
  }
});

test("範例清單：每份範例都在，壞檔都標了 JSON Schema 擋不擋得住", async () => {
  const man = JSON.parse(readFileSync(join(FIX, "..", "schema", "fixtures.manifest.json"), "utf8"));
  const listed = new Set(man.fixtures.map((e: any) => e.fixture));
  for (const c of await loadConcepts())
    for (const f of Object.keys(c.fixtures)) assert.ok(listed.has(`fixtures/${c.name}/${f}`), `${c.name}/${f} 不在清單裡`);
  for (const e of man.fixtures.filter((x: any) => !x.valid)) assert.equal(typeof e.json_schema_blocks, "boolean", e.fixture);
  // 獨立對照：這兩份的擋下原因只有跨欄位規則（seq 連續、done 要有 session_id），JSON Schema 擋不住
  const get = (f: string) => man.fixtures.find((e: any) => e.fixture === f);
  assert.equal(get("fixtures/job/invalid/events_seq_gap.json").json_schema_blocks, false);
  assert.equal(get("fixtures/report/invalid/total_score_field.json").json_schema_blocks, true);
});

test("決策模型結果範例：ok 的三種題型與逾時都過", () => {
  const files = ["noul_ok.json", "choice_ok.json", "score_null_confidence.json", "timeout.json"];
  for (const f of files) {
    const res = parse(JudgeResult, load(`judge_result/${f}`));
    assert.equal(res.success, true, `${f}: ${res.error?.message}`);
  }
  assert.equal(load("judge_result/score_null_confidence.json").confidence, null);
  assert.equal(typeof load("judge_result/score_null_confidence.json").choice, "number");
});
