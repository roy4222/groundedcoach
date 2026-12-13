/**
 * MCP 命名表的參數（PM 12/11 的兩條合約變更）：
 * - vision_analyze_set 加選填 session_id：上傳工作給的代號，vision 照它存檔，網頁才查得到同一份 session。
 * - verifier 參數補齊：check_claim 加 rule_id、joint、required_view；rewrite 加 allowed_facts。
 * 參數照 D1c 假站的轉法（src/groundedcoach/mcp/stubs.py 的 params_schema）變成 JSON Schema，
 * 再拿合格、不合格的呼叫去驗：合格的過、不合格的擋。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { z } from "zod";

const ROOT = join(import.meta.dirname, "..");
const json = (rel: string): any => JSON.parse(readFileSync(join(ROOT, rel), "utf8"));
const entry = (ns: string, kind: "tools" | "prompts", local: string): any => {
  const e = json(`mcp/${ns}.json`)[kind].find((x: any) => x.local_name === local);
  assert.ok(e, `${ns}.json 沒有 ${local}`);
  return e;
};
const param = (e: any, name: string): any => {
  const p = e.params.find((x: any) => x.name === name);
  assert.ok(p, `${e.mounted_name} 沒有參數 ${name}`);
  return p;
};

/** 和 stubs.py params_schema 同一套轉法（default、description 不影響驗證，略過）。 */
function argsSchema(params: any[]) {
  const properties: Record<string, any> = {};
  const required: string[] = [];
  for (const p of params) {
    const prop: any = { type: p.type };
    if (p.type === "array" && p.items) prop.items = { type: p.items };
    if ("pattern" in p) prop.pattern = p.pattern;
    properties[p.name] = prop;
    if (p.required) required.push(p.name);
  }
  return z.fromJSONSchema({ type: "object", properties, required });
}
const ok = (e: any, args: object) => assert.equal(argsSchema(e.params).safeParse(args).success, true, JSON.stringify(args));
const blocked = (e: any, args: object) =>
  assert.equal(argsSchema(e.params).safeParse(args).success, false, `應該擋：${JSON.stringify(args)}`);

test("vision_analyze_set 有選填 session_id：給上傳工作的代號就照它存檔；帶路徑或空字串擋", () => {
  const e = entry("vision", "tools", "analyze_set");
  const sid = param(e, "session_id");
  assert.deepEqual([sid.type, sid.required], ["string", false]);
  // 寫入工具：必填的 user_id 不變（命名表 check 的規則）
  assert.equal(param(e, "user_id").required, true);

  const base = { user_id: "demo_novice", exercise: "bicep_curl", video_ref: "uploads/demo.mp4" };
  ok(e, base); // 不給：vision 自己產生
  ok(e, { ...base, session_id: "s_job_20261211022133_9d2137da" }); // 上傳工作給的代號
  ok(e, { ...base, session_id: json("fixtures/session/bicep_curl.json").session_id });
  ok(e, { ...base, session_id: json("fixtures/job/done.json").session_id });
  for (const bad of ["../demo-bicep-0001", "a/b", "demo.json", "", "s job"]) blocked(e, { ...base, session_id: bad });
  blocked(e, { ...base, session_id: 42 });
});

test("verifier_check_claim 參數補齊：rule_id、joint、required_view 都是選填；型別不對擋", () => {
  const e = entry("verifier", "tools", "check_claim");
  for (const n of ["rule_id", "joint", "required_view"]) assert.equal(param(e, n).required, false, n);
  assert.deepEqual([param(e, "required_view").type, param(e, "required_view").items], ["array", "string"]);

  const base = { session_id: "demo-bicep-0001", claim_text: "Your upper arm swung forward on rep 3." };
  ok(e, base); // 期中的呼叫方式照樣可以
  const ruleId = json("fixtures/standards/bicep_curl.json").rules[0].rule_id;
  ok(e, { ...base, rule_id: ruleId, joint: "right_elbow" });
  ok(e, { ...base, required_view: ["front"] });
  blocked(e, { ...base, rule_id: 5 });
  blocked(e, { ...base, joint: ["right_elbow"] });
  blocked(e, { ...base, required_view: [1] });
});

test("verifier_rewrite 參數補齊：allowed_facts 是選填字串（MCP 的 prompt 參數只能是字串）", () => {
  const e = entry("verifier", "prompts", "rewrite");
  const facts = param(e, "allowed_facts");
  assert.deepEqual([facts.type, facts.required, facts.default], ["string", false, ""]);

  const base = { session_id: "demo-bicep-0001", claim_text: "Elbow bent 170 degrees.", reason_code: "rule_exists_unsupported" };
  ok(e, base);
  ok(e, { ...base, allowed_facts: '["rep 3: upper_arm_swing_deg 41"]' }); // JSON 陣列也是用字串傳
  blocked(e, { ...base, allowed_facts: ["rep 3: upper_arm_swing_deg 41"] });
});

test("profile_get_policy 加選填 lang（ROY-759）：不給照背景的語言；只收 en、zh", () => {
  const e = entry("profile", "tools", "get_policy");
  const lang = param(e, "lang");
  assert.deepEqual([lang.type, lang.required], ["string", false]);
  assert.equal(param(e, "user_id").required, true);
  assert.equal(param(e, "exercise").required, true);

  const base = { user_id: "demo_injured", exercise: "bicep_curl" };
  ok(e, base); // 舊的呼叫方式（10_profile 站、休息建議）照樣可以
  ok(e, { ...base, lang: "zh" });
  ok(e, { ...base, lang: "en" });
  for (const bad of ["fr", "", "zh-TW", "ZH"]) blocked(e, { ...base, lang: bad });
  blocked(e, { ...base, lang: 1 });
});
