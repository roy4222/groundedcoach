/**
 * npm run api:check -- --base <網址>：照合約打每個端點，驗狀態碼、回應格式（含跨欄位規則）、路徑參數對得上。
 * mock 和真後端用同一支；端點表來自各概念的 `endpoints`，加端點不用改這裡（除非它用了新的路徑參數）。
 *
 *   --base <網址>        必填，例 http://localhost:8787
 *   --scenario <名>      每個請求加 ?scenario=<名>（只有 mock 認得，見 mock/handler.ts 的 SCENARIOS）
 *   --token <碼>         帶 Authorization: Bearer <碼>；沒給讀環境變數 GC_API_TOKEN（不印出來）
 *   --user <id>          讀取用的使用者（預設 demo_novice）
 *   --write-user <id>    PUT 背景、上傳用的使用者（預設 apicheck_user；不要用真人的）
 *   --session <id>       指定 session；沒給就拿紀錄的第一筆
 *   --video <檔>         上傳的影片（預設 mock/assets/pattern.mp4；沒有就送 1 KB 假檔，只有 mock 會收）
 *   --read-only          不打 POST／PUT（記 SKIP，結束碼不因 SKIP 變 1）
 *   --timeout <毫秒>     每個請求的逾時（預設 15000）
 *
 * 路徑參數從前面的回應拿：動作目錄 → {exercise}、紀錄 → {session_id}、上傳 → {job_id}、session → {keyframe_id}。
 * 結束碼：0 全部 PASS（選配端點回 404 記 SKIP）；1 有 FAIL 或必要端點沒驗到；2 用法錯誤。
 */
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import type { Endpoint } from "../src/common.ts";
import { ErrorResponse } from "../src/common.ts";
import { ERROR_CODES } from "../src/errors.ts";
import { type Concept, FIXTURES, formatIssues, loadConcepts, parse, readJson, ROOT } from "./lib.ts";

let values: Record<string, string | boolean | undefined>;
try {
  ({ values } = parseArgs({
    options: {
      base: { type: "string" },
      scenario: { type: "string" },
      token: { type: "string" },
      user: { type: "string", default: "demo_novice" },
      "write-user": { type: "string", default: "apicheck_user" },
      session: { type: "string" },
      video: { type: "string" },
      "read-only": { type: "boolean", default: false },
      timeout: { type: "string", default: "15000" },
    },
  }));
} catch (e) {
  console.error(`api:check: ${(e as Error).message}`);
  process.exit(2);
}
if (typeof values.base !== "string" || !/^https?:\/\//.test(values.base)) {
  console.error("api:check: 要給 --base <http(s) 網址>\n用法：npm --prefix contracts run api:check -- --base http://localhost:8787");
  process.exit(2);
}
const base = values.base.replace(/\/+$/, "");
const scenario = values.scenario as string | undefined;
const token = (values.token as string | undefined) ?? process.env.GC_API_TOKEN;
const writeUser = values["write-user"] as string;
const readOnly = values["read-only"] as boolean;
const timeoutMs = Number(values.timeout) || 15000;

/** 每種回應能提供哪些路徑參數。 */
const HARVEST: Record<string, (b: any) => Record<string, unknown>> = {
  Catalog: (b) => ({ exercise: b?.exercises?.find((e: any) => e?.status === "available")?.id }),
  // 最新的一組可能還在分析或失敗了（report_available: false），GET /api/sessions/{id} 會 404：挑有報告的。
  History: (b) => ({ session_id: b?.sessions?.find?.((s: any) => s?.report_available === true)?.session_id }),
  JobCreated: (b) => ({ job_id: b?.job_id }),
  Session: (b) => ({ keyframe_id: b?.keyframes?.[0]?.id }),
};
const known: Record<string, string> = { user_id: values.user as string };
if (typeof values.session === "string") known.session_id = values.session;

let pass = 0;
let fail = 0;
let skip = 0;
let requiredSkip = 0;
const line = (tag: string, label: string, detail: string, more: string[] = []) => {
  console.log(`${tag.padEnd(5)} ${label.padEnd(58)} ${detail}`);
  for (const m of more) console.log(`      ${m}`);
};

type Probe = { c: Concept; ep: Endpoint; params: string[] };
const label = (ep: Endpoint) => `${ep.method.padEnd(4)} ${ep.path}`;

function videoBytes(): Uint8Array {
  const p = typeof values.video === "string" ? resolve(process.env.INIT_CWD ?? process.cwd(), values.video) : join(ROOT, "mock/assets/pattern.mp4");
  if (existsSync(p)) return new Uint8Array(readFileSync(p));
  if (typeof values.video === "string") {
    console.error(`api:check: 找不到影片 ${p}`);
    process.exit(2);
  }
  return new Uint8Array(1024);
}

async function call(method: string, path: string, body?: RequestInit["body"], contentType?: string) {
  const url = new URL(base + path);
  if (scenario) url.searchParams.set("scenario", scenario);
  const headers: Record<string, string> = {};
  if (token) headers.authorization = `Bearer ${token}`;
  if (contentType) headers["content-type"] = contentType;
  return fetch(url, { method, headers, body, signal: AbortSignal.timeout(timeoutMs) });
}

function describe(status: number, text: string): string {
  try {
    const e = JSON.parse(text);
    if (parse(ErrorResponse, e).success) return `${e.error.code}: ${e.error.message}`;
  } catch {}
  return text.replace(/\s+/g, " ").slice(0, 120) || `(空的 body，HTTP ${status})`;
}

async function probe(p: Probe, vals: Record<string, string>) {
  const { ep, c } = p;
  if (readOnly && ep.method !== "GET") {
    skip++;
    return line("SKIP", label(ep), "--read-only");
  }
  const path = ep.path.replace(/\{(\w+)\}/g, (_m, k: string) => encodeURIComponent(vals[k]!));
  let body: RequestInit["body"] | undefined;
  let ct: string | undefined;
  if (ep.request === "multipart") {
    const form = new FormData();
    form.set("video", new Blob([videoBytes()], { type: "video/mp4" }), "apicheck.mp4");
    form.set("exercise", known.exercise ?? "bicep_curl");
    form.set("user_id", writeUser);
    body = form;
  } else if (ep.request) {
    const ex = Object.entries(c.fixtures).find(([f, s]) => s === ep.request && !f.startsWith("invalid/"));
    if (!ex) {
      fail++;
      return line("FAIL", label(ep), `src/${c.name}.ts 沒有 ${ep.request} 的範例檔可以送`);
    }
    body = JSON.stringify(readJson(join(FIXTURES, c.name, ex[0])));
    ct = "application/json";
  }
  let res: Response;
  let text: string;
  try {
    res = await call(ep.method, path, body, ct);
    // 二進位端點只在狀態對的時候丟掉 body；狀態不對時讀成文字，才印得出錯誤原因。
    const binaryOk = ep.response === null && res.status === ep.status;
    text = binaryOk ? "" : await res.text();
    if (binaryOk) await res.arrayBuffer();
  } catch (e) {
    fail++;
    const err = e as Error & { cause?: { code?: string } };
    return line("FAIL", label(ep), `連不到：${err.cause?.code ?? err.name}: ${err.message}`);
  }
  if (ep.optional && res.status === 404) {
    skip++;
    return line("SKIP", label(ep), "選配端點，後端回 404");
  }
  if (res.status !== ep.status) {
    fail++;
    return line("FAIL", label(ep), `HTTP ${res.status}，要 ${ep.status}`, [describe(res.status, text)]);
  }
  const type = res.headers.get("content-type") ?? "";
  if (ep.response === null) {
    const want = ep.content_type ?? "";
    const ok = want.endsWith("/*") ? type.startsWith(want.slice(0, -1)) : type.startsWith(want);
    if (!ok) {
      fail++;
      return line("FAIL", label(ep), `Content-Type 是 ${type || "（沒有）"}，要 ${want}`);
    }
    pass++;
    return line("PASS", label(ep), `${res.status} ${type.split(";")[0]}`);
  }
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    fail++;
    return line("FAIL", label(ep), `不是 JSON（Content-Type ${type || "沒有"}）`, [describe(res.status, text)]);
  }
  const harvest = HARVEST[ep.response];
  if (harvest)
    for (const [k, v] of Object.entries(harvest(data)))
      if (typeof v === "string" && v !== "" && known[k] === undefined) known[k] = v;
  const r = parse(c.schemas[ep.response]!, data);
  const problems = r.success ? [] : formatIssues(r.error);
  for (const k of ["user_id", "session_id", "job_id", "exercise"])
    if (vals[k] !== undefined && p.params.includes(k) && data && typeof data === "object" && k in data && (data as any)[k] !== vals[k])
      problems.push(`$.${k}: 是 ${JSON.stringify((data as any)[k])}，路徑上是 ${vals[k]}`);
  if (problems.length) {
    fail++;
    return line("FAIL", label(ep), `${res.status} ${ep.response} 不合合約`, problems.slice(0, 8));
  }
  pass++;
  line("PASS", label(ep), `${res.status} ${ep.response}`);
}

/** 錯誤格式：不存在的 job 要回 404 與 {error:{code:"not_found"}}。 */
async function probeError() {
  const lbl = "GET  /api/jobs/{job_id}（不存在的 id）";
  try {
    const res = await call("GET", "/api/jobs/apicheck-no-such-job");
    const text = await res.text();
    let data: any = null;
    try {
      data = JSON.parse(text);
    } catch {}
    const ok = res.status === 404 && parse(ErrorResponse, data).success && data.error.code === "not_found";
    if (ok) {
      pass++;
      return line("PASS", lbl, `404 ErrorResponse not_found`);
    }
    fail++;
    const known_ = typeof data?.error?.code === "string" && Object.hasOwn(ERROR_CODES, data.error.code) ? "" : "（代碼不在 src/errors.ts）";
    line("FAIL", lbl, `要 404 與 {error:{code:"not_found"}}；實際 HTTP ${res.status}${known_}`, [describe(res.status, text)]);
  } catch (e) {
    fail++;
    line("FAIL", lbl, `連不到：${(e as Error).message}`);
  }
}

const concepts = await loadConcepts();
const pending: Probe[] = concepts.flatMap((c) =>
  c.endpoints.map((ep) => ({ c, ep, params: [...ep.path.matchAll(/\{(\w+)\}/g)].map((m) => m[1]!) })),
);
console.log(`api:check  base=${base}  scenario=${scenario ?? "-"}  user=${known.user_id}  token=${token ? "有" : "沒有"}`);
const valsFor = (p: Probe): Record<string, string> => ({ ...known, ...(p.ep.method === "GET" ? {} : { user_id: writeUser }) });
for (let progressed = true; progressed && pending.length; ) {
  progressed = false;
  for (const p of [...pending]) {
    const vals = valsFor(p);
    if (!p.params.every((k) => vals[k] !== undefined)) continue;
    pending.splice(pending.indexOf(p), 1);
    progressed = true;
    await probe(p, vals);
  }
}
for (const p of pending) {
  const missing = p.params.filter((k) => valsFor(p)[k] === undefined).map((k) => `{${k}}`);
  skip++;
  if (!p.ep.optional) requiredSkip++;
  const hint = missing.includes("{session_id}") ? "（使用者沒有紀錄時用 --session 指定）" : "";
  line("SKIP", label(p.ep), `缺 ${missing.join("、")}：前面的端點沒給${hint}`);
}
await probeError();
const total = concepts.reduce((n, c) => n + c.endpoints.length, 0);
console.log(`\napi:check: ${pass} PASS, ${fail} FAIL, ${skip} SKIP（${total} 個端點＋錯誤格式 1 項）`);
process.exit(fail === 0 && (readOnly || requiredSkip === 0) ? 0 : 1);
