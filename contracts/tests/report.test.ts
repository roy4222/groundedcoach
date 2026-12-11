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

// ROY-727 合約變更：meta 只在最後加 model，既有 4 鍵的名稱、順序、型別不變
test("報告 meta：既有 4 鍵名稱、順序、型別不變，model 接在最後、是字串或 null、必填", () => {
  assert.deepEqual(Object.keys(Report.shape.meta.shape), ["source", "verified_by", "prompt_ref", "llm_fallback", "model"]);
  const schema = JSON.parse(readFileSync(join(FIX, "..", "schema", "report.schema.json"), "utf8"));
  const meta = schema.$defs.Report.properties.meta;
  const shape = (p: any) => (p.anyOf ? p.anyOf.map((x: any) => x.type) : [p.type]);
  assert.deepEqual(shape(meta.properties.source), ["string"]);
  assert.deepEqual(shape(meta.properties.verified_by), ["string", "null"]);
  assert.deepEqual(shape(meta.properties.prompt_ref), ["string", "null"]);
  assert.deepEqual(shape(meta.properties.llm_fallback), ["boolean"]);
  assert.deepEqual(shape(meta.properties.model), ["string", "null"]);
  assert.deepEqual(meta.required, ["source", "verified_by", "prompt_ref", "llm_fallback", "model"]);
  assert.equal(meta.additionalProperties, false);
});

test("報告 meta.model：五份範例都填了模型 id；llm_fallback 是 true 時 model 一定是 null", () => {
  for (const name of REPORTS) {
    const m = load(`report/${name}.json`).meta;
    assert.equal(m.llm_fallback, false, name);
    assert.equal(typeof m.model, "string", name);
  }
  const r = load("report/all_verified.json");
  Object.assign(r.meta, { llm_fallback: true, model: null });
  const ok = parse(Report, r);
  assert.equal(ok.success, true, ok.error?.issues.map((i) => i.message).join("\n"));
  r.meta.model = "qwen/qwen4-35b-a3b";
  const bad = parse(Report, r);
  assert.equal(bad.success, false);
  assert.deepEqual(bad.error!.issues.map((i) => i.path.join(".")), ["meta.model"], "只能是這條規則擋的");
});

test("報告 meta.model：反方向合約不管（llm_fallback false、model null 照過，例：fixture 來源沒呼叫模型）；少了 model 鍵就擋", () => {
  const r = load("report/all_verified.json");
  r.meta.model = null;
  const ok = parse(Report, r);
  assert.equal(ok.success, true, ok.error?.issues.map((i) => i.message).join("\n"));
  delete r.meta.model;
  assert.equal(parse(Report, r).success, false, "不適用填 null，不省略 key");
  r.meta.model = "";
  assert.equal(parse(Report, r).success, false, "空字串不算模型 id");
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

test("範例的 evidence 只用數據列頂層的欄位（PM 決定，不用 metrics.* 巢狀路徑）", () => {
  for (const name of REPORTS) {
    const r = load(`report/${name}.json`);
    for (const c of [...r.claims, ...r.removed])
      for (const e of c.evidence) assert.doesNotMatch(e.field, /\./, `${name} ${c.id} ${e.field}`);
  }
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

// 「或」條件觸發時檢查列記主條件的特徵和值；句子照實寫實際觸發的條件（12/10 真實案例），合約不能擋（PR #20 審查 r2）
const OR_BASIS = {
  rule_id: "trunk_swing", feature: "shoulder_shift_norm", op: ">", threshold: 0.1, value: 0.12,
  triggered_by: "or:shoulder_shift_norm", value_status: "proposed", source_url: "https://arxiv.org/abs/2006.11718",
};

test("只被「或」條件觸發的合法報告不被擋（Coach 寫法：basis 和檢查列一樣寫主條件＋triggered_by，實際值放 evidence）", () => {
  const r = load("report/all_verified.json");
  const s2 = r.claims[1];
  Object.assign(s2, {
    text: "Keep your torso still: your shoulders shifted on rep 6.",
    evidence: [{ rep: 6, field: "shoulder_shift_norm", value: 0.12 }],
    check_ids: ["r6:trunk_swing"],
  });
  s2.basis.rule = { ...OR_BASIS, feature: "trunk_swing_deg", threshold: 10, value: 9.4 };
  s2.rank_reason.n_reps = 1;
  const res = parse(Report, r);
  assert.equal(res.success, true, res.error?.issues.map((i) => i.message).join("\n"));
  s2.basis.rule.triggered_by = "primary"; // 9.4 > 10 不成立，寫主條件觸發就是 12/10 那句錯話
  assert.equal(parse(Report, r).success, false);
});

test("合法報告不被擋：句子照實用「或」條件（肩膀位移 0.12 > 0.10）當根據", () => {
  const r = load("report/all_verified.json");
  const s2 = r.claims[1];
  Object.assign(s2, {
    text: "Keep your torso still: your shoulders shifted on rep 6.",
    evidence: [{ rep: 6, field: "shoulder_shift_norm", value: 0.12 }],
    check_ids: ["r6:trunk_swing"],
  });
  s2.basis.rule = OR_BASIS;
  s2.rank_reason.n_reps = 1;
  const res = parse(Report, r);
  assert.equal(res.success, true, res.error?.issues.map((i) => i.message).join("\n"));
});

test("合法報告不被擋：無法判斷的句子用「或」條件當根據", () => {
  const r = load("report/rule_model_disagree.json");
  r.claims[1].basis.rule = OR_BASIS;
  const res = parse(Report, r);
  assert.equal(res.success, true, res.error?.issues.map((i) => i.message).join("\n"));
});

test("system1.text 可以到 8000 字（ROY-666），超過或放影像就擋", () => {
  const r = load("report/with_system1.json");
  r.system1.text = "a".repeat(8000);
  assert.equal(parse(Report, r).success, true, "8000 字要過");
  r.system1.text = "a".repeat(8001);
  assert.equal(parse(Report, r).success, false, "8001 字要擋");
  r.system1.text = "ok data:image/png;base64,iVBORw0KGgo";
  assert.equal(parse(Report, r).success, false, "base64 要擋");
});

// 單選題（ROY-606）：probability＝題庫標成「有」的選項機率加總（C8：只有 large 算有，slight 算沒有）；
// cannot_tell 很高時是 uncertain，不是 no
function withChoiceRow(probs: Record<string, number>, pYes: number, verdict: string) {
  const r = load("report/all_verified.json");
  const row = r.reps[0].checks[0]; // r1:upper_arm_swing，規則沒標
  Object.assign(row.model, {
    question_id: "q_upper_arm_swing_level", choice: Object.entries(probs).sort((a, b) => b[1] - a[1])[0]![0],
    probabilities: probs, probability: pYes, verdict,
  });
  row.cross_check = verdict === "no"
    ? { status: "agree", reason_code: null, can_say: true }
    : verdict === "yes"
      ? { status: "disagree", reason_code: "rule_model_disagree", can_say: false }
      : { status: "rule_only", reason_code: "model_uncertain", can_say: false };
  row.outcome = verdict === "no" ? "ok" : "undecidable";
  return r;
}

// 被擋時，要確定是指定的那條規則擋的（看 issue 路徑的最後兩段），不是剛好被別條擋
function blockedAt(r: unknown, field: "model.verdict" | "model.probability"): boolean {
  const res = parse(Report, r);
  return !res.success && res.error.issues.some((i) => i.path.slice(-2).join(".") === field);
}
const blockedByVerdict = (r: unknown) => blockedAt(r, "model.verdict");

test("單選題：cannot_tell 0.95 時 verdict 是 uncertain，不被擋（PR #20 ROY-606）", () => {
  const r = withChoiceRow({ none: 0.03, slight: 0.01, large: 0.01, cannot_tell: 0.95 }, 0.01, "uncertain");
  const res = parse(Report, r);
  assert.equal(res.success, true, res.error?.issues.map((i) => i.message).join("\n"));
});

test("單選題：「沒有」加總 ≥ 0.7 是 no；「有」的加總沒到 0.7 卻寫 yes 就擋", () => {
  assert.equal(parse(Report, withChoiceRow({ none: 0.9, slight: 0.04, large: 0.01, cannot_tell: 0.05 }, 0.01, "no")).success, true);
  assert.equal(blockedByVerdict(withChoiceRow({ none: 0.3, slight: 0.1, large: 0.5, cannot_tell: 0.1 }, 0.5, "yes")), true);
  assert.equal(blockedByVerdict(withChoiceRow({ none: 0.3, slight: 0.1, large: 0.5, cannot_tell: 0.1 }, 0.5, "no")), true);
});

test("單選題：「有」的加總 ≥ 0.7 卻寫 uncertain 或 no 就擋", () => {
  const probs = { none: 0.1, slight: 0.1, large: 0.75, cannot_tell: 0.05 };
  assert.equal(blockedByVerdict(withChoiceRow(probs, 0.75, "uncertain")), true, "寫 uncertain 要擋");
  assert.equal(blockedByVerdict(withChoiceRow(probs, 0.75, "no")), true, "寫 no 要擋");
});

test("單選題門檻邊界：「有」剛好 0.7 寫 yes、剛好 0.3 寫 no 都過", () => {
  for (const [probs, p, verdict] of [
    [{ none: 0.2, slight: 0.1, large: 0.7, cannot_tell: 0 }, 0.7, "yes"],
    [{ none: 0.6, slight: 0.1, large: 0.3, cannot_tell: 0 }, 0.3, "no"],
  ] as const) {
    const res = parse(Report, withChoiceRow(probs, p, verdict));
    assert.equal(res.success, true, `${p} ${verdict}: ${res.error?.issues.map((i) => i.message).join("\n")}`);
  }
});

test("單選題四捨五入：「沒有」0.70、「有」0.31（加總 1.01）寫 no 會擋，要填 uncertain", () => {
  // C8：「沒有」＝none＋slight＝0.70、「有」＝large＝0.31
  const probs = { none: 0.6, slight: 0.1, large: 0.31, cannot_tell: 0 };
  assert.equal(blockedByVerdict(withChoiceRow(probs, 0.31, "no")), true, "寫 no 要擋");
  const res = parse(Report, withChoiceRow(probs, 0.31, "uncertain"));
  assert.equal(res.success, true, res.error?.issues.map((i) => i.message).join("\n"));
});

test("單選題 C8：只有 large 算「有」，slight 0.16＋large 0.15 不能算成「有」0.31", () => {
  const probs = { none: 0.69, slight: 0.16, large: 0.15, cannot_tell: 0 };
  assert.equal(blockedAt(withChoiceRow(probs, 0.31, "uncertain"), "model.probability"), true, "把 slight 算進「有」要擋");
  // 只算 large：「有」0.15 ≤ 0.3、「沒有」（none＋slight）0.85 ≥ 0.7，是 no
  const res = parse(Report, withChoiceRow(probs, 0.15, "no"));
  assert.equal(res.success, true, res.error?.issues.map((i) => i.message).join("\n"));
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
