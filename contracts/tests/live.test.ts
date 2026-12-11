/**
 * C1f 即時格式的測試：10 下的時間軸過、每種事件都有範例、三種壞輸入先紅後綠、端點表和 api.md 一致。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import {
  DATA_CHANNEL_LABEL,
  fixtures,
  LiveEvent,
  type LiveEventType,
  LiveEventTimeline,
  LiveSession,
  liveEndpoints,
  MAX_CUES_PER_SET,
  schemas,
} from "../src/live.ts";
import { formatIssues, parse } from "../scripts/lib.ts";

const ROOT = join(import.meta.dirname, "..");
const FIX = join(ROOT, "fixtures", "live_event");
const load = (f: string): any => JSON.parse(readFileSync(join(FIX, f), "utf8"));
const reasons = (schema: any, data: unknown): string[] => {
  const r = parse(schema, data);
  return r.success ? [] : formatIssues(r.error);
};

test("10 下的時間軸：hello 開頭、count 1 到 10、提示不超過 3 則、set_end 之後 report_ready 同一個 session_id", () => {
  const tl = load("bicep_curl_10reps.json");
  assert.deepEqual(reasons(LiveEventTimeline, tl), []);
  assert.equal(tl[0].type, "hello");
  assert.deepEqual(
    tl.filter((e: any) => e.type === "rep_counted").map((e: any) => [e.set, e.count]),
    Array.from({ length: 10 }, (_, i) => [1, i + 1]),
  );
  const cues = tl.filter((e: any) => e.type === "cue");
  assert.ok(cues.length >= 1 && cues.length <= MAX_CUES_PER_SET);
  const end = tl.findIndex((e: any) => e.type === "set_end");
  const ready = tl.findIndex((e: any) => e.type === "report_ready");
  assert.ok(end > 0 && ready > end);
  assert.equal(tl[end].count, 10);
  assert.equal(tl[ready].session_id, tl[end].session_id);
  assert.equal(tl.at(-1).type, "closed");
  // 前端照 t 重播：t 不倒退、seq 遞增
  for (let i = 1; i < tl.length; i++) assert.ok(tl[i].t >= tl[i - 1].t && tl[i].seq > tl[i - 1].seq);
});

test("每一種事件在範例時間軸裡至少出現一次", () => {
  const all: LiveEventType[] = LiveEvent.options.map((o) => o.shape.type.value);
  assert.equal(all.length, 12);
  const seen = new Set(
    ["bicep_curl_10reps.json", "ws_resume_discarded.json"].flatMap((f) => load(f).map((e: any) => e.type)),
  );
  assert.deepEqual(all.filter((t) => !seen.has(t)), []);
});

test("先紅後綠：一組第 4 則提示被擋，3 則以內都過", () => {
  const tl = load("bicep_curl_10reps.json");
  const cue = tl.find((e: any) => e.type === "cue");
  // 在 set_end 前面多插幾則提示（時間和前一則相同），seq 重編
  const withCues = (extra: number) => {
    const out = structuredClone(tl);
    const end = out.findIndex((e: any) => e.type === "set_end");
    const t = out[end - 1].t;
    out.splice(end, 0, ...Array.from({ length: extra }, (_, k) => ({ ...cue, t, reps: [8 + k, 9 + k] })));
    return out.map((e: any, i: number) => ({ ...e, seq: i + 1 }));
  };
  assert.deepEqual(reasons(LiveEventTimeline, withCues(1)), []); // 範例 2 則＋1＝3 則
  const r = reasons(LiveEventTimeline, withCues(2));
  assert.ok(r.some((x) => x.includes(`第 1 組的重大錯誤提示超過 ${MAX_CUES_PER_SET} 則`)), r.join("\n"));
});

test("先紅後綠：未知的事件型別、關鍵點不是 17 點都被擋", () => {
  const tl = load("bicep_curl_10reps.json");
  const kp = tl.find((e: any) => e.type === "keypoints");
  assert.deepEqual(reasons(LiveEvent, kp), []);
  assert.deepEqual(reasons(LiveEvent, { ...kp, kp: kp.kp.slice(0, 16) }), ["$.kp: kp 要剛好 17 點"]);
  assert.match(reasons(LiveEvent, { ...kp, kp: [...kp.kp, kp.kp[0]] })[0]!, /kp 要剛好 17 點/);
  const r = reasons(LiveEvent, { ...kp, type: "form_score" });
  assert.match(r[0]!, /^\$\.type: Invalid discriminator value/);
});

test("續接：中途的 hello 要 resumed 且帶目前的 set、count；斷線期間 seq 可以跳號", () => {
  const tl = load("ws_resume_discarded.json");
  assert.deepEqual(reasons(LiveEventTimeline, tl), []);
  const i = tl.findIndex((e: any, k: number) => k > 0 && e.type === "hello");
  assert.ok(tl[i].seq > tl[i - 1].seq + 1, "範例要示範續接後 seq 跳號");
  const wrong = structuredClone(tl);
  wrong[i].count = 0;
  assert.ok(reasons(LiveEventTimeline, wrong).some((x) => x.includes("續接的 hello 要帶目前的值")));
  const notResumed = structuredClone(tl);
  notResumed[i].resumed = false;
  assert.ok(reasons(LiveEventTimeline, notResumed).some((x) => x.includes("resumed 是 false")));
  assert.ok(reasons(LiveEvent, { ...tl[0], count: 3 }).some((x) => x.includes("第一次接上")));
});

test("closed 之後不能再有事件；report_ready 要對到 set_end 的 session_id", () => {
  const tl = load("bicep_curl_10reps.json");
  const after = [...tl, { type: "stats", seq: tl.at(-1).seq + 1, t: tl.at(-1).t, received: 1, dropped: 0, fps: 0 }];
  assert.ok(reasons(LiveEventTimeline, after).some((x) => x.includes("已經 closed")));
  const wrong = structuredClone(tl);
  wrong.find((e: any) => e.type === "report_ready").session_id = "demo-other";
  assert.ok(reasons(LiveEventTimeline, wrong).some((x) => x.includes("沒有 session_id 是 demo-other 的 set_end")));
});

test("場次狀態：closed 才有 closed_reason；waiting 沒有 transport", () => {
  const closed = load("session_closed.json");
  assert.deepEqual(reasons(LiveSession, closed), []);
  assert.ok(reasons(LiveSession, { ...closed, closed_reason: null }).some((x) => x.includes("closed_reason")));
  const waiting = load("session_created.json");
  assert.ok(reasons(LiveSession, { ...waiting, transport: "ws" }).some((x) => x.includes("waiting")));
});

test("端點表：schema 都在、範例檔用回應 schema、api.md 每個端點和 DataChannel 名稱都有寫", () => {
  const api = readFileSync(join(ROOT, "api.md"), "utf8");
  for (const ep of liveEndpoints) {
    assert.ok(ep.path.startsWith("/api/live/"), ep.path);
    assert.ok(ep.response in schemas, `${ep.path} 的回應 ${ep.response}`);
    if (ep.request !== null) assert.ok(ep.request in schemas, `${ep.path} 的請求 ${ep.request}`);
    for (const f of ep.fixtures) assert.equal(fixtures[f], ep.response === "LiveEvent" ? "LiveEventTimeline" : ep.response, f);
    assert.ok(api.includes(`| ${ep.method} | \`${ep.path}\` | ${ep.status} |`), `api.md 沒有 ${ep.method} ${ep.path}`);
  }
  assert.ok(api.includes(`\`${DATA_CHANNEL_LABEL}\``));
});
