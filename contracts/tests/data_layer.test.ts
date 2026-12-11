/**
 * ROY-650 步驟 1：背景、policy、目錄、標準、題庫。
 * 期中欄位的期望值抄自期中（`src/groundedcoach/schema/exercise.py`、`exercises/bicep_curl/rules.json`），不從合約推回來。
 */
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { Catalog } from "../src/catalog.ts";
import { z } from "zod";
import { Policy } from "../src/policy.ts";
import { CANNOT_TELL, Questions } from "../src/questions.ts";
import { Report } from "../src/report.ts";
import { MIDTERM_RULE_FIELD_MAP, Standards } from "../src/standards.ts";
import { DEMO_USERS, ProfileUpdate, UserId, UserProfile } from "../src/user_profile.ts";
import { formatIssues, parse } from "../scripts/lib.ts";

const ROOT = join(import.meta.dirname, "..", "..");
const FIX = join(ROOT, "contracts", "fixtures");
const load = (rel: string): any => JSON.parse(readFileSync(join(FIX, rel), "utf8"));

// schema/exercise.py:27-37 FORM_CHECK_FIELDS
const MIDTERM_FORM_CHECK_FIELDS = [
  "id", "feature", "op", "value", "message", "required_joints", "required_view", "source", "value_status",
];

test("standards 範例：彎舉 4 條規則，每條都含期中 9 欄，值和期中 rules.json 一樣", () => {
  assert.deepEqual(Object.keys(MIDTERM_RULE_FIELD_MAP), MIDTERM_FORM_CHECK_FIELDS);
  const std = load("standards/bicep_curl.json");
  assert.equal(parse(Standards, std).success, true);
  const midterm = JSON.parse(
    readFileSync(join(ROOT, "src/groundedcoach/exercises/bicep_curl/rules.json"), "utf8"),
  ).form_checks;
  assert.equal(std.rules.length, 4);
  std.rules.forEach((rule: any, i: number) => {
    const old = midterm[i];
    for (const f of MIDTERM_FORM_CHECK_FIELDS) {
      const key = MIDTERM_RULE_FIELD_MAP[f]!;
      assert.ok(key in rule, `rules[${i}] 少了期中欄位 ${f}（這裡叫 ${key}）`);
      const got = f === "source" ? rule.source.url : rule[key];
      assert.deepEqual(got, old[f], `rules[${i}].${key} 和期中 ${f} 不一樣`);
    }
  });
});

test("standards：規則的出處一定要有網址；不是網址也擋", () => {
  const std = load("standards/bicep_curl.json");
  std.rules[0].source.url = "Pose Trainer 論文";
  const r = parse(Standards, std);
  assert.equal(r.success, false);
  assert.ok(formatIssues(r.error!).some((x) => x.startsWith("$.rules[0].source.url: 要是 http(s) 網址")));
});

test("user_id：隨機碼與示範使用者過；斜線、點、大寫、太短都擋", () => {
  for (const ok of [crypto.randomUUID(), ...DEMO_USERS, "abc"]) assert.equal(UserId.safeParse(ok).success, true, ok);
  for (const bad of ["demo/novice", "../etc", "a.b.c", "Demo_Novice", "ab", "x".repeat(65), ""])
    assert.equal(UserId.safeParse(bad).success, false, bad);
});

test("user_profile：三位示範使用者＋一份沒填背景的預設（新手、無傷病）", () => {
  const byId = Object.fromEntries(DEMO_USERS.map((u) => [u, load(`user_profile/${u}.json`)]));
  assert.deepEqual(
    DEMO_USERS.map((u) => byId[u].level),
    ["beginner", "intermediate", "advanced"],
  );
  assert.deepEqual(byId.demo_injured.injuries.map((x: any) => x.area), ["shoulder"]);
  const d = load("user_profile/default.json");
  assert.equal(parse(UserProfile, d).success, true);
  assert.deepEqual([d.is_default, d.level, d.injuries, d.updated_at], [true, "beginner", [], null]);
  d.level = "advanced";
  assert.ok(formatIssues(parse(UserProfile, d).error!).some((x) => x.includes("is_default 時是預設值")));
});

test("身高至少 50（PM 12/11，ROY-631）、體重要大於 0；沒填可以是 null", () => {
  const p = load("user_profile/demo_novice.json");
  const cases = [["height_cm", 49, "height_cm 至少 50"], ["height_cm", 0, "height_cm 至少 50"], ["height_cm", -170, "height_cm 至少 50"],
    ["weight_kg", 0, "weight_kg 要大於 0"], ["weight_kg", -1, "weight_kg 要大於 0"]] as const;
  for (const [k, v, msg] of cases) {
    const r = parse(UserProfile, { ...p, [k]: v });
    assert.equal(r.success, false, `${k}=${v} 應該被擋`);
    assert.ok(formatIssues(r.error!).some((x) => x.startsWith(`$.${k}: ${msg}`)), `${k}=${v}`);
  }
  assert.equal(parse(UserProfile, { ...p, height_cm: 50 }).success, true);
  assert.equal(parse(UserProfile, { ...p, height_cm: null, weight_kg: null }).success, true);
});

test("動作目錄的拍攝提示不寫距離（PM 12/11，ROY-631）：只說哪些部位要入鏡", () => {
  const DISTANCE = /steps? away|meters?|\bm\b|公尺|公分|幾步|兩三步|步遠|離.{0,3}步/;
  for (const f of ["catalog/exercises.json", "catalog/one_exercise.json"])
    for (const e of load(f).exercises)
      for (const t of Object.values(e.camera?.tips ?? {}) as string[])
        assert.doesNotMatch(t, DISTANCE, `${f} ${e.id}: ${t}`);
});

test("PUT 的 body（ProfileUpdate）只收使用者自己填的鍵", () => {
  const update = Object.keys(ProfileUpdate.shape);
  const profile = Object.keys(UserProfile.shape);
  assert.ok(update.every((k) => profile.includes(k)));
  for (const k of ["user_id", "updated_at", "is_demo", "is_default"]) assert.ok(!update.includes(k), k);
  assert.equal(parse(ProfileUpdate, load("user_profile/update_example.json")).success, true);
});

test("policy：三份對到三位示範使用者；新手 2 個、其他 3 個；有肩傷的往上報 shoulder", () => {
  const [nov, inj, adv] = DEMO_USERS.map((u) => load(`policy/${u}.json`));
  assert.deepEqual([nov.user_id, inj.user_id, adv.user_id], [...DEMO_USERS]);
  assert.deepEqual([nov.max_to_fix, inj.max_to_fix, adv.max_to_fix], [2, 3, 3]);
  assert.equal(nov.tone, "plain");
  assert.ok(inj.escalate_joints.includes("shoulder"));
  assert.ok(inj.cautions.some((c: any) => c.basis === "injury:shoulder"));
});

test("policy.max_to_fix 的上限和 C1 報告的 policy.max_to_fix 一樣（審查 r1 必修 2）：4 擋", () => {
  const max = (schema: any) => schema.maximum;
  const policyMax = max((z.toJSONSchema(Policy) as any).properties.max_to_fix);
  const reportMax = max((z.toJSONSchema(Report, { io: "input" }) as any).properties.policy.properties.max_to_fix);
  assert.equal(policyMax, reportMax, `Policy 上限 ${policyMax}，Report 上限 ${reportMax}`);
  const p = { ...load("policy/demo_advanced.json"), max_to_fix: reportMax };
  assert.equal(parse(Policy, p).success, true);
  const over = parse(Policy, { ...p, max_to_fix: reportMax + 1 });
  assert.ok(formatIssues(over.error!).some((x) => x.startsWith("$.max_to_fix: Too big")), String(over.success));
});

test("policy 不收規則門檻：任何門檻鍵都擋", () => {
  for (const k of ["value", "threshold", "upper_arm_swing_deg"]) {
    const p = { ...load("policy/demo_novice.json"), [k]: 40 };
    assert.ok(formatIssues(parse(Policy, p).error!).some((x) => x.includes(`Unrecognized key: "${k}"`)), k);
  }
});

test("questions：每題選擇題都有「看不出來」；對到的規則都在 standards 裡", () => {
  const q = load("questions/bicep_curl.json");
  assert.equal(parse(Questions, q).success, true);
  const ruleIds = new Set(load("standards/bicep_curl.json").rules.map((r: any) => r.rule_id));
  const choices = q.questions.filter((x: any) => x.type === "choice");
  assert.ok(choices.length > 0);
  for (const c of choices) assert.ok(CANNOT_TELL in c.criteria, c.question_id);
  for (const x of q.questions) if (x.maps_to_rule !== null) assert.ok(ruleIds.has(x.maps_to_rule), x.question_id);
  assert.deepEqual([...new Set(q.questions.map((x: any) => x.type))].sort(), ["choice", "noul", "score"]);
});

test("catalog：A 區塊的 5 個動作；彎舉可用、常見錯誤都對到規則；其他 coming_soon", () => {
  const c = load("catalog/exercises.json");
  assert.equal(parse(Catalog, c).success, true);
  assert.deepEqual(
    c.exercises.map((e: any) => e.id),
    ["bicep_curl", "goblet_squat", "shoulder_press", "bent_over_row", "lateral_raise"],
  );
  const [curl, ...rest] = c.exercises;
  assert.equal(curl.status, "available");
  const ruleIds = load("standards/bicep_curl.json").rules.map((r: any) => r.rule_id);
  assert.deepEqual(curl.common_errors.map((e: any) => e.rule_id), ruleIds);
  assert.deepEqual(curl.camera.must_include, ["head", "hips", "feet"]);
  assert.ok(rest.every((e: any) => e.status === "coming_soon"));
  // 可用的動作在 D2c 的動作外掛資料夾（main 上真的有）要有 rules.json 與 features.py
  for (const e of c.exercises.filter((x: any) => x.status === "available"))
    for (const f of ["rules.json", "features.py"])
      assert.ok(existsSync(join(ROOT, "src/groundedcoach/exercises", e.id, f)), `${e.id}/${f}`);
  const bad = structuredClone(c);
  bad.exercises[0].camera = null;
  assert.ok(formatIssues(parse(Catalog, bad).error!).some((x) => x.includes("available 的動作要有 camera")));
});

test("standards 的 extra 也不能放圖片（ROY-618 的無影像守門）：巢狀字串換成 base64 影像或超過 2000 字都擋", () => {
  const s = load("standards/bicep_curl.json");
  assert.equal(parse(Standards, s).success, true);
  const at = s.rules.findIndex((r: any) => r.extra && Object.keys(r.extra).length > 0);
  assert.ok(at >= 0, "範例要有一條規則帶 extra，這條測試才有東西驗");
  for (const bad of ["data:image/jpeg;base64,/9j/4AAQSkZJRg", "x".repeat(2001)]) {
    for (const extra of [{ note: bad }, { or: [{ feature: bad, op: ">", value: 0.1 }] }]) {
      const copy = structuredClone(s);
      copy.rules[at].extra = extra;
      assert.equal(parse(Standards, copy).success, false, `${JSON.stringify(extra).slice(0, 60)} 沒被擋`);
    }
  }
});
