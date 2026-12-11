/**
 * 步驟 1 的測試：期中欄位還在、範例檔過、守門有效、匯出的物件不收多餘的鍵。
 * 期望值抄自期中 `src/groundedcoach/schema/`（獨立來源），不從合約推回來。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { z } from "zod";
import { ProgressEventList } from "../src/job.ts";
import { RepRow, Session } from "../src/session.ts";
import { buildSchemaFile, formatIssues, loadConcepts, parse } from "../scripts/lib.ts";

const FIX = join(import.meta.dirname, "..", "fixtures");
const load = (rel: string): any => JSON.parse(readFileSync(join(FIX, rel), "utf8"));

// schema/session.py:6-9 SESSION_FIELDS
const MIDTERM_SESSION = [
  "session_id", "source", "exercise", "model", "rules_version", "counter_mode", "summary",
  "reps", "unobservable", "perf",
];
// schema/rep.py:9-13 REP_ROW_FIELDS
const MIDTERM_REP_ROW = [
  "rep", "exercise", "side", "t_start", "t_end", "counted", "reject_reason",
  "min_elbow", "max_elbow", "shoulder_rise", "trunk_swing_deg", "body_line_deg",
  "min_knee", "keypoint_conf", "view", "view_confidence", "visible_joints", "flags",
];

test("Session：期中 10 鍵在最前面、順序不變，新鍵接在後面", () => {
  const keys = Object.keys(Session.shape);
  assert.deepEqual(keys.slice(0, 10), MIDTERM_SESSION);
  assert.ok(keys.length > 10);
});

// schema/session.py:19 SESSION_PERF_FIELDS ＋ D2a2（ROY-684）的兩欄
test("perf：期中 3 欄在前，後面接 pose_ms_total、count_ms_total", () => {
  assert.deepEqual(Object.keys(Session.shape.perf.shape), [
    "e2e_fps", "pose_ms_p50", "pose_ms_p95", "pose_ms_total", "count_ms_total",
  ]);
  assert.deepEqual(Object.keys(load("session/bicep_curl.json").perf).slice(3), ["pose_ms_total", "count_ms_total"]);
});

test("perf 的兩個新欄是選填：只有期中 3 欄、或填 null 都過；填字串就擋", () => {
  const s = load("session/bicep_curl.json");
  const only3 = structuredClone(s);
  delete only3.perf.pose_ms_total;
  delete only3.perf.count_ms_total;
  assert.equal(parse(Session, only3).success, true, "期中只輸出 3 欄的 session 要過");
  const nulls = structuredClone(s);
  Object.assign(nulls.perf, { pose_ms_total: null, count_ms_total: null });
  assert.equal(parse(Session, nulls).success, true);
  const bad = structuredClone(s);
  bad.perf.pose_ms_total = "7560 ms";
  assert.equal(parse(Session, bad).success, false);
});

test("RepRow：期中 18 欄在最前面、順序不變，metrics、rule_checks 接在後面", () => {
  assert.deepEqual(Object.keys(RepRow.shape), [...MIDTERM_REP_ROW, "metrics", "rule_checks"]);
});

test("rule_checks 的「或」條件：feature、threshold、value 記觸發的那個條件（PM 12/11，ROY-687 驗收 5）", () => {
  const rc = load("session/bicep_curl.json").reps[5].rule_checks.find((c: any) => c.rule_id === "trunk_swing");
  assert.deepEqual(
    [rc.status, rc.triggered_by, rc.feature, rc.op, rc.threshold, rc.value],
    ["flagged", "or:shoulder_shift_norm", "shoulder_shift_norm", ">", 0.1, 0.12],
  );
});

test("RepRow 頂層可以多放特徵值：數字或 null 過；字串、物件就擋（PM 12/11）", () => {
  const s = load("session/bicep_curl.json");
  Object.assign(s.reps[5], { shoulder_shift_norm: 0.12, upper_arm_range_deg: null });
  assert.equal(parse(Session, s).success, true);
  for (const bad of ["0.12", { v: 0.12 }, [0.12]]) {
    const b = load("session/bicep_curl.json");
    b.reps[5].shoulder_shift_norm = bad;
    const r = parse(Session, b);
    assert.equal(r.success, false, JSON.stringify(bad));
    assert.ok(
      formatIssues(r.error!).some((x) => x.startsWith("$.reps[5].shoulder_shift_norm")),
      formatIssues(r.error!).join("\n"),
    );
  }
});

test("bicep_curl.json 過；刪掉任一下的 min_elbow 就擋，並指出路徑", () => {
  const s = load("session/bicep_curl.json");
  assert.equal(parse(Session, s).success, true);
  delete s.reps[2].min_elbow;
  const r = parse(Session, s);
  assert.equal(r.success, false);
  assert.ok(
    formatIssues(r.error!).some((x) => x.startsWith("$.reps[2].min_elbow: 缺少必填鍵")),
    formatIssues(r.error!).join("\n"),
  );
});

/** 走過每個字串葉節點，換成 replacement 後交給 schema 驗。 */
function stringLeaves(v: unknown, path: (string | number)[] = []): (string | number)[][] {
  if (typeof v === "string") return [path];
  if (Array.isArray(v)) return v.flatMap((x, i) => stringLeaves(x, [...path, i]));
  if (v && typeof v === "object") return Object.entries(v).flatMap(([k, x]) => stringLeaves(x, [...path, k]));
  return [];
}
function setAt(obj: any, path: (string | number)[], value: unknown) {
  const copy = structuredClone(obj);
  let cur = copy;
  for (const p of path.slice(0, -1)) cur = cur[p];
  cur[path.at(-1)!] = value;
  return copy;
}

test("無影像守門：每個概念的合法範例裡，任何一個字串換成 base64 影像或超過 2000 字都會被擋", async () => {
  const guarded: [string, z.ZodType][] = [];
  for (const c of await loadConcepts())
    for (const [f, spec] of Object.entries(c.fixtures))
      if (typeof spec === "string") guarded.push([`${c.name}/${f}`, c.schemas[spec] as z.ZodType]);
  let total = 0;
  for (const [rel, schema] of guarded) {
    const data = load(rel);
    const leaves = stringLeaves(data);
    total += leaves.length;
    for (const leaf of leaves) {
      // 例外：報告的 system1.text 上限 8000（ROY-666），用 8001 字測
      const long = leaf.slice(-2).join(".") === "system1.text" ? 8001 : 2001;
      for (const bad of ["data:image/jpeg;base64,/9j/4AAQSkZJRg", "x".repeat(long)]) {
        const r = parse(schema, setAt(data, leaf, bad));
        assert.equal(r.success, false, `${rel} ${leaf.join(".")} 放 ${bad.slice(0, 12)}… 沒被擋`);
      }
    }
  }
  assert.ok(guarded.length >= 8 && total > 100, `只掃到 ${guarded.length} 份、${total} 個字串`);
});

test("job 範例有四種：排隊中、問決策模型第 3 下／共 6 下、完成、某一步失敗", () => {
  assert.equal(load("job/queued.json").state, "queued");
  const running = load("job/running_judge.json");
  assert.equal(running.state, "running");
  const judge = running.stages.find((s: any) => s.state === "running");
  assert.equal(judge.id, "judge");
  assert.deepEqual(judge.progress, { current: 3, total: 6 });
  const done = load("job/done.json");
  assert.equal(done.state, "done");
  assert.ok(done.stages.every((s: any) => s.state === "done" || s.state === "skipped"));
  assert.ok(done.stages.some((s: any) => s.state === "skipped"), "完成的範例要有一站被跳過（沒帶 compare）");
  const failed = load("job/failed.json");
  assert.equal(failed.state, "failed");
  assert.equal(failed.stages.filter((s: any) => s.state === "failed").length, 1);
});

test("事件清單：upload → 各站 start／end、有 mcp_call 與 progress → done，seq 從 1 連續", () => {
  const ev = load("job/events.json");
  assert.deepEqual(ev.map((e: any) => e.seq), ev.map((_: unknown, i: number) => i + 1));
  assert.deepEqual([ev[0].step_id, ev[0].phase], ["upload", "end"]);
  assert.deepEqual([ev.at(-1).step_id, ev.at(-1).phase, ev.at(-1).state], ["done", "end", "done"]);
  assert.ok(ev.some((e: any) => e.phase === "mcp_call"));
  assert.ok(ev.some((e: any) => e.phase === "progress"));
  const steps = new Set(ev.filter((e: any) => e.phase === "start").map((e: any) => e.step_id));
  for (const s of steps)
    assert.ok(ev.some((e: any) => e.step_id === s && e.phase === "end"), `${s} 有 start 沒有 end`);
  // 被跳過的站：總管只發 end（state＝skipped），不發 start
  const skipped = ev.filter((e: any) => e.phase === "end" && e.state === "skipped");
  assert.ok(skipped.length >= 1, "要有一站被跳過");
  for (const e of skipped) assert.ok(!steps.has(e.step_id), `${e.step_id} 被跳過卻有 start`);
});

// ROY-727：mcp_call 的 stub＝回應 meta 標了假站；其他 phase 填 null（和 kind、name、ok 同一條規則）
test("事件的 stub：mcp_call 是布林（假站 true 也過），其他 phase 一定是 null", () => {
  const ev = load("job/events.json");
  for (const e of ev) assert.equal(e.stub, e.phase === "mcp_call" ? false : null, `seq ${e.seq}`);
  const iCall = ev.findIndex((e: any) => e.phase === "mcp_call");
  const iStart = ev.findIndex((e: any) => e.phase === "start");
  const blockedAtStub = (list: unknown, i: number) => {
    const res = parse(ProgressEventList, list);
    return !res.success && res.error.issues.some((x) => x.path.join(".") === `${i}.stub`);
  };

  const fake = structuredClone(ev);
  fake[iCall].stub = true;
  const ok = parse(ProgressEventList, fake);
  assert.equal(ok.success, true, ok.error?.issues.map((x) => x.message).join("\n"));

  const noStub = structuredClone(ev);
  noStub[iCall].stub = null;
  assert.equal(blockedAtStub(noStub, iCall), true, "mcp_call 的 stub 是 null 要擋");

  for (const v of [false, true]) {
    const onStart = structuredClone(ev);
    onStart[iStart].stub = v;
    assert.equal(blockedAtStub(onStart, iStart), true, `start 事件帶 stub ${v} 要擋`);
  }

  const missing = structuredClone(ev);
  delete missing[iStart].stub;
  assert.equal(parse(ProgressEventList, missing).success, false, "不省略 key：少了 stub 要擋");
});

// 例外只有每一下的數據列：頂層多的欄位是規則條件用到的特徵值，只收數字或 null（PM 12/11，ROY-687）
const OPEN_OBJECTS: Record<string, unknown> = {
  "session #/$defs/rep_row": { type: ["number", "null"] },
};

test("匯出的 JSON Schema：每個有 properties 的物件都 additionalProperties: false（rep_row 例外）", async () => {
  for (const c of await loadConcepts()) {
    const doc = JSON.parse(buildSchemaFile(c));
    const walk = (n: any, at: string) => {
      if (!n || typeof n !== "object") return;
      const where = `${c.name} ${at}`;
      if (n.type === "object" && n.properties)
        assert.deepEqual(n.additionalProperties, where in OPEN_OBJECTS ? OPEN_OBJECTS[where] : false, where);
      for (const [k, v] of Object.entries(n)) walk(v, `${at}/${k}`);
    };
    walk(doc, "#");
  }
});
