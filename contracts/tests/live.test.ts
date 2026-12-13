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
  WS_CLOSE_CODES,
} from "../src/live.ts";
import { ERROR_CODES } from "../src/errors.ts";
import { Lang, Slug } from "../src/common.ts";
import { UserId } from "../src/user_profile.ts";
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
    const add = (k: number) => ({ ...cue, t, rep: 9 + k, n_in_set: 3 + k, reps: [8 + k, 9 + k] });
    out.splice(end, 0, ...Array.from({ length: extra }, (_, k) => add(k)));
    return out.map((e: any, i: number) => ({ ...e, seq: i + 1 }));
  };
  assert.deepEqual(reasons(LiveEventTimeline, withCues(1)), []); // 範例 2 則＋1＝3 則
  const r = reasons(LiveEventTimeline, withCues(2));
  assert.ok(r.some((x) => x.includes(`一組最多 ${MAX_CUES_PER_SET} 則重大錯誤提示`)), r.join("\n"));
  // n_in_set 寫錯（第 4 則還寫 3）也擋得下：時間軸自己數
  const lying = withCues(2).map((e: any) => (e.type === "cue" ? { ...e, n_in_set: Math.min(e.n_in_set, 3) } : e));
  const r2 = reasons(LiveEventTimeline, lying);
  assert.ok(r2.some((x) => x.includes(`第 1 組的重大錯誤提示超過 ${MAX_CUES_PER_SET} 則`)), r2.join("\n"));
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
  const live = load("session_live.json");
  assert.ok(reasons(LiveSession, { ...live, state: "disconnected", transport: null }).some((x) => x.includes("disconnected")));
});

test("匯出檔的 pattern 沒有旗標也對得上 HTTP 範例的字串欄位（後端用 JSON Schema 驗；PR 自查 r1：m 旗標被丟掉）", () => {
  const doc = JSON.parse(readFileSync(join(ROOT, "schema", "live_event.schema.json"), "utf8"));
  const patterns = (node: any): string[] => [node?.pattern, ...(node?.allOf ?? []).map((x: any) => x.pattern)].filter(Boolean);
  let checked = 0;
  for (const [f, name] of Object.entries(fixtures)) {
    if (typeof name !== "string" || !["LiveSession", "RtcOffer", "RtcAnswer", "LiveSessionCreate"].includes(name)) continue;
    const props = doc.$defs[name].properties;
    for (const [k, v] of Object.entries(load(f)))
      if (typeof v === "string")
        for (const p of patterns(props[k])) {
          assert.ok(new RegExp(p, "u").test(v), `${f} 的 ${k} 對不上匯出的 pattern ${p}`);
          checked++;
        }
  }
  assert.ok(checked > 10, `只比對了 ${checked} 個 pattern`);
});

test("cue 的 value 要真的觸發規則；set_discarded 的 reason 對得上 count；續接的 hello 要同一場", () => {
  const tl = load("bicep_curl_10reps.json");
  const cue = tl.find((e: any) => e.type === "cue");
  assert.deepEqual(reasons(LiveEvent, cue), []);
  assert.ok(reasons(LiveEvent, { ...cue, value: cue.threshold }).some((x) => x.includes("value 要照 op 超過 threshold")));
  assert.ok(reasons(LiveEvent, { ...cue, rep: cue.rep + 1 }).some((x) => x.includes("rep 要是 reps 的最後一下")));
  // 根據攤平在最外層（PM 12/11 更正：不另包 evidence 物件）
  for (const k of ["reps", "feature", "op", "threshold", "value", "unit", "rep", "n_in_set"]) assert.ok(k in cue, k);
  assert.ok(reasons(LiveEvent, { ...cue, evidence: {} }).some((x) => x.includes('Unrecognized key: "evidence"')));
  // set_end 帶被擋下的提示；指到還沒算到的下就擋
  const end = tl.find((e: any) => e.type === "set_end");
  assert.ok(end.cues_suppressed.length > 0);
  const late = structuredClone(tl);
  late.find((e: any) => e.type === "set_end").cues_suppressed[0].reps = [11];
  assert.ok(reasons(LiveEventTimeline, late).some((x) => x.includes("指到第 11 下")));
  const ws = load("ws_resume_discarded.json");
  const disc = ws.find((e: any) => e.type === "set_discarded");
  assert.ok(reasons(LiveEvent, { ...disc, reason: "no_reps" }).some((x) => x.includes("reason")));
  const i = ws.findIndex((e: any, k: number) => k > 0 && e.type === "hello");
  const other = structuredClone(ws);
  other[i].live_id = "00000000000000000000000000000000";
  assert.ok(reasons(LiveEventTimeline, other).some((x) => x.includes("續接的 hello 要是同一場")));
});

test("端點表：schema 都在、範例檔用回應 schema、api.md 每個端點和 DataChannel 名稱都有寫", () => {
  const api = readFileSync(join(ROOT, "api.md"), "utf8");
  for (const ep of liveEndpoints) {
    assert.ok(ep.path.startsWith("/api/live/"), ep.path);
    assert.ok(ep.response in schemas, `${ep.path} 的回應 ${ep.response}`);
    if (ep.request !== null) assert.ok(ep.request in schemas, `${ep.path} 的請求 ${ep.request}`);
    for (const f of ep.fixtures) assert.equal(fixtures[f], ep.response === "LiveEvent" ? "LiveEventTimeline" : ep.response, f);
    const row = api.split("\n").find((l) => l.startsWith(`| ${ep.method} | \`${ep.path}\` |`));
    assert.ok(row, `api.md 沒有 ${ep.method} ${ep.path}`);
    // 逐欄比對：成功碼、驗證、請求、回應、範例檔（api.md 這張表是手寫的，不能和 liveEndpoints 漂移）
    const [, , status, auth, request, response, files] = row.split(" | ").map((c) => c.replace(/^\| | \|$/g, ""));
    assert.equal(status, String(ep.status), `${ep.path} 的成功碼`);
    assert.equal(auth, ep.auth === "demo_code" ? "示範碼" : "live_id", `${ep.path} 的驗證`);
    assert.ok(ep.request === null ? request === "—" : request!.startsWith(ep.request), `${ep.path} 的請求：${request}`);
    assert.equal(response, ep.response, `${ep.path} 的回應`);
    assert.equal(files, ep.fixtures.map((f) => `\`${f}\``).join("、"), `${ep.path} 的範例檔`);
  }
  assert.ok(api.includes(`\`${DATA_CHANNEL_LABEL}\``));
});

test("WebSocket 關閉碼：表裡每一個都寫進 api.md；被接走的舊連線以 closed（superseded）收尾也是合法的時間軸（PM 12/11 加 4408、4409）", () => {
  const api = readFileSync(join(ROOT, "api.md"), "utf8");
  assert.deepEqual(Object.keys(WS_CLOSE_CODES), ["1000", "1009", "4404", "4408", "4409"]);
  for (const code of Object.keys(WS_CLOSE_CODES)) assert.ok(api.includes(`| ${code} |`), `api.md 沒有關閉碼 ${code}`);
  const tl = load("bicep_curl_10reps.json");
  const cut = tl.findIndex((e: any) => e.type === "rep_counted" && e.count === 3);
  const old = [...tl.slice(0, cut + 1), { type: "closed", seq: tl[cut].seq + 1, t: tl[cut].t, reason: "superseded" }];
  assert.deepEqual(reasons(LiveEventTimeline, old), []);
  // 同一支手機換連線、舊連線還開著：closed（superseded）後緊接同一場續接的 hello，接著算
  const hello = { ...tl[0], seq: tl[cut].seq + 2, t: tl[cut].t, resumed: true, set: 1, count: 3, transport: "webrtc" };
  const next = { ...tl[cut + 1], seq: tl[cut].seq + 3 };
  assert.equal(next.type, "rep_counted");
  assert.deepEqual(reasons(LiveEventTimeline, [...old, hello, next]), []);
  // 其他原因的 closed、隔了一則才接、換成別場的 hello 都擋
  const idle = old.map((e: any) => (e.type === "closed" ? { ...e, reason: "idle" } : e));
  assert.ok(reasons(LiveEventTimeline, [...idle, hello]).some((x) => x.includes("已經 closed")));
  const late = [...old, { type: "stats", seq: hello.seq - 1, t: hello.t, received: 1, dropped: 0, fps: 0 }, hello];
  assert.ok(reasons(LiveEventTimeline, late).some((x) => x.includes("已經 closed")));
  const other = { ...hello, live_id: "00000000000000000000000000000000" };
  assert.ok(reasons(LiveEventTimeline, [...old, other]).some((x) => x.includes("續接的 hello 要是同一場")));
});

test("和 C1c 共用：user_id、exercise 用同一個 UserId、Slug；「即時」一節寫的錯誤代碼都在代碼表、狀態碼對得上", () => {
  assert.equal(schemas.LiveSessionCreate.shape.user_id, UserId);
  assert.equal(schemas.LiveSessionCreate.shape.exercise, Slug);
  const created = load("session_created.json");
  assert.ok(reasons(LiveSession, { ...created, user_id: "Demo/User" }).some((x) => x.startsWith("$.user_id:")));
  const api = readFileSync(join(ROOT, "api.md"), "utf8");
  const live = api.slice(api.indexOf("## 7. 即時"));
  const used = [...live.matchAll(/(?<!\d)(\d{3}) `([a-z_]+)`/g)].map((m) => [Number(m[1]), m[2]!] as const);
  assert.ok(used.length >= 3, `只找到 ${used.length} 個錯誤代碼`);
  const table: Record<string, { status: number | null }> = ERROR_CODES;
  for (const [status, code] of used) assert.equal(table[code]?.status, status, `${status} ${code} 不在代碼表或狀態碼不同`);
});

test("建場次可以帶介面語言 lang（ROY-619 PM 第 3 輪）：選填、值和上傳的 lang 一樣是 en｜zh；沒帶照舊", () => {
  const create = schemas.LiveSessionCreate;
  assert.equal(create.shape.lang.unwrap(), Lang);
  assert.deepEqual(reasons(create, load("session_create.json")), [], "沒帶 lang 的舊 body 照樣過");
  const zh = load("session_create_zh.json");
  assert.equal(zh.lang, "zh");
  assert.deepEqual(reasons(create, zh), []);
  assert.deepEqual(reasons(create, { ...zh, lang: "en" }), []);
  for (const bad of ["jp", "", null, "ZH"])
    assert.ok(reasons(create, { ...zh, lang: bad }).some((x) => x.startsWith("$.lang:")), `lang ${JSON.stringify(bad)} 要擋`);
  const doc = JSON.parse(readFileSync(join(ROOT, "schema", "live_event.schema.json"), "utf8"));
  const def = doc.$defs.LiveSessionCreate;
  assert.deepEqual(def.properties.lang.enum, ["en", "zh"]);
  assert.deepEqual([...def.required].sort(), ["exercise", "user_id"], "匯出檔裡 lang 不是必填");
});
