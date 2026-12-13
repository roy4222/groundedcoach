/**
 * mockFetch：沒有後端也拿得到整套假資料。只用 Web 標準的 Request／Response，Node（mock/server.ts）與
 * 前端 Worker（src/web/worker/index.ts）都用它；宿主注入概念模組（src/<概念>.ts）與讀範例檔的函式。
 *
 * 端點表來自各概念的 `endpoints`，回應來自 `fixtures/`：加概念、加端點不用改這裡。
 * 只有幾個端點要動態產生：上傳與工作進度（照 job_id 裡的起始時間推算，不存狀態）、關鍵幀（占位圖）、影片、存背景。
 * 查詢參數：`?scenario=<情境>`（見 SCENARIOS）、`?delay=<毫秒>`（模擬慢，最多 30000）。
 */
import type { z } from "zod";
import type { Endpoint, FixtureManifest } from "../src/common.ts";
import { ERROR_CODES, type ErrorCode } from "../src/errors.ts";
import { DEMO_USERS, UserId } from "../src/user_profile.ts";

export type ConceptModule = {
  endpoints?: Endpoint[];
  schemas?: Record<string, z.ZodType>;
  fixtures?: FixtureManifest;
};

export type MockHost = {
  /** 概念名 → 模組（src/<概念>.ts）。 */
  modules: Record<string, ConceptModule>;
  /** 讀 fixtures/<概念>/<檔>。 */
  loadFixture: (concept: string, file: string) => unknown | Promise<unknown>;
  /** 讀 mock/assets/<檔>；沒有回 null。 */
  loadAsset?: (name: string) => Uint8Array | null | Promise<Uint8Array | null>;
  /** 測試用：現在時間（毫秒）。 */
  now?: () => number;
};

export const SCENARIOS: Record<string, string> = {
  broken: "每個端點都回不合合約的資料（invalid/ 的壞檔，沒有就少一個鍵）；二進位端點回錯的 Content-Type",
  failed: "上傳的工作在 pose 站失敗（error.code 是 timeout），之後各站 skipped",
  unreachable: "模擬 Pi 離線：每個端點都回 502 HTML（Cloudflare 連不到來源時的樣子）",
  empty: "紀錄、每週回空陣列",
  one_exercise: "動作目錄只有彎舉",
  no_video: "session 沒有影片（media.video_url 是 null），取影片回 404 not_found",
  disagree: "決策模型和規則意見不同（端點的 fixtures 有 disagree.json 才生效；報告端點加進來後放 fixtures/report/disagree.json）",
  "<錯誤代碼>": "例 too_large、rate_limited、unauthorized：除了 /api/health，每個端點都回那個錯誤",
};

/** mock 工作的時間表：排隊 0.5 秒，各站照 job/done.json 的毫秒數壓縮到約 10 秒跑完。 */
const QUEUE_MS = 500;
const JOB_MS = 10_000;
const DEMO_SESSION_ID = "demo-bicep-0001";
const ASSET_VIDEO = "pattern.mp4";
const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "authorization, content-type",
  "access-control-allow-methods": "GET, POST, PUT, OPTIONS",
  "access-control-expose-headers": "content-range, retry-after",
};

type Route = { concept: string; ep: Endpoint; re: RegExp; params: string[] };
type Ctx = {
  host: MockHost;
  route: Route;
  params: Record<string, string>;
  scenario: string | null;
  url: URL;
  now: number;
};

const json = (body: unknown, status = 200, extra: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...CORS, ...extra } });

export function errorResponse(code: ErrorCode, message: string, extra: Record<string, string> = {}) {
  return json({ error: { code, message } }, ERROR_CODES[code].status ?? 500, extra);
}

function routes(modules: MockHost["modules"]): Route[] {
  const out: Route[] = [];
  for (const [concept, mod] of Object.entries(modules))
    for (const ep of mod.endpoints ?? []) {
      const params: string[] = [];
      // {名字} → 一段路徑；其他字元照字面比（路徑裡只有 / 與英數，先跳脫特殊字元以防萬一）
      const pattern = ep.path.replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace(/\{(\w+)\}/g, (_m, name: string) => {
        params.push(name);
        return "([^/]+)";
      });
      out.push({ concept, ep, re: new RegExp(`^${pattern}$`), params });
    }
  return out;
}

export async function mockFetch(request: Request, host: MockHost): Promise<Response> {
  const url = new URL(request.url);
  const now = host.now?.() ?? Date.now();
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  const scenario = url.searchParams.get("scenario");
  const delay = Math.min(Number(url.searchParams.get("delay") ?? 0) || 0, 30_000);
  if (delay > 0) await new Promise((r) => setTimeout(r, delay));

  if (scenario === "unreachable")
    return new Response("<html><body><h1>502 Bad gateway</h1><p>Origin is unreachable (mock)</p></body></html>", {
      status: 502,
      headers: { "content-type": "text/html", ...CORS },
    });

  const all = routes(host.modules);
  const matched = all.filter((r) => r.re.test(url.pathname));
  if (matched.length === 0) return errorResponse("not_found", `no such endpoint: ${url.pathname}`);
  const route = matched.find((r) => r.ep.method === request.method);
  if (!route) return errorResponse("method_not_allowed", `${request.method} not allowed on ${url.pathname}`);
  let values: string[];
  try {
    values = route.re.exec(url.pathname)!.slice(1).map(decodeURIComponent);
  } catch {
    return errorResponse("bad_request", `malformed percent-encoding in ${url.pathname}`);
  }
  const params = Object.fromEntries(route.params.map((p, i) => [p, values[i]!]));

  const isHealth = route.ep.path === "/api/health";
  const auth = request.headers.get("authorization");
  if (!isHealth && auth !== null && !/^Bearer \S+$/.test(auth))
    return errorResponse("unauthorized", "Authorization must be 'Bearer <demo code>'");
  if (!isHealth && scenario && Object.hasOwn(ERROR_CODES, scenario) && ERROR_CODES[scenario as ErrorCode].status !== null) {
    const code = scenario as ErrorCode;
    return errorResponse(code, `mock scenario ${code}`, code === "rate_limited" ? { "retry-after": "5" } : {});
  }
  if (params.user_id !== undefined && !UserId.safeParse(params.user_id).success)
    return errorResponse("bad_request", "user_id must match ^[a-z0-9_-]{3,64}$");

  const ctx: Ctx = { host, route, params, scenario, url, now };
  const key = `${route.ep.method} ${route.ep.path}`;
  const special = SPECIAL[key];
  if (special) return special(ctx, request);
  return fixtureResponse(ctx);
}

// ---------------------------------------------------------------- 範例檔

/** 從端點的範例檔挑一份：情境同名 → 路徑參數同名（例 demo_novice.json）→ 預設（default／empty）→ 第一份。 */
function pickFixture(ctx: Ctx): string | null {
  const files = ctx.route.ep.fixtures;
  const has = (name: string) => files.includes(`${name}.json`);
  if (ctx.scenario && has(ctx.scenario)) return `${ctx.scenario}.json`;
  for (const v of Object.values(ctx.params)) if (has(v)) return `${v}.json`;
  if (ctx.params.exercise !== undefined) return null; // 沒有這個動作的範例 → 404
  if (ctx.params.user_id !== undefined) for (const d of ["default", "empty"]) if (has(d)) return `${d}.json`;
  return files[0] ?? null;
}

async function fixtureResponse(ctx: Ctx, patch?: (body: any) => void): Promise<Response> {
  const { ep } = ctx.route;
  if (ctx.scenario === "broken") return brokenResponse(ctx);
  const file = pickFixture(ctx);
  if (file === null) return errorResponse("not_found", `not found: ${ctx.url.pathname}`);
  const body: any = structuredClone(await ctx.host.loadFixture(ctx.route.concept, file));
  // 範例檔裡的 user_id、session_id、job_id 換成路徑上的，回應才前後一致
  for (const k of ["user_id", "session_id", "job_id"] as const)
    if (ctx.params[k] !== undefined && body && typeof body === "object" && k in body) body[k] = ctx.params[k];
  patch?.(body);
  return json(body, ep.status);
}

/** broken：invalid/ 裡同一個 schema 的第一份壞檔；沒有就拿正常範例刪掉第一個鍵。 */
async function brokenResponse(ctx: Ctx): Promise<Response> {
  const { ep, concept } = ctx.route;
  if (ep.response === null)
    return new Response("not an image or video (mock scenario broken)", { status: ep.status, headers: { "content-type": "text/plain", ...CORS } });
  const manifest = ctx.host.modules[concept]?.fixtures ?? {};
  const bad = Object.entries(manifest).find(([, s]) => typeof s !== "string" && s.schema === ep.response);
  if (bad) return json(await ctx.host.loadFixture(concept, bad[0]), ep.status);
  const good = ep.fixtures[0];
  const body: any = good ? structuredClone(await ctx.host.loadFixture(concept, good)) : {};
  if (Array.isArray(body)) body.push({ unexpected: true });
  else delete body[Object.keys(body)[0] ?? ""];
  return json(body, ep.status);
}

// ---------------------------------------------------------------- 工作（job）

type StageTpl = { id: string; name: { en: string; zh?: string }; ms: number; mcp_tool: string | null; tool_calls: any[]; progress: any };
type Timed = { tpl: StageTpl; start: number; end: number; ms: number };

/** job_id＝mock-<起始毫秒 36 進位>[-failed]。 */
export function makeJobId(t0: number, failed: boolean) {
  return `mock-${t0.toString(36)}${failed ? "-failed" : ""}`;
}
function parseJobId(id: string): { t0: number; failed: boolean } | null {
  const m = /^mock-([0-9a-z]+)(-failed)?$/.exec(id);
  if (!m) return null;
  const t0 = parseInt(m[1]!, 36);
  return Number.isFinite(t0) ? { t0, failed: Boolean(m[2]) } : null;
}

async function timeline(ctx: Ctx) {
  const done: any = await ctx.host.loadFixture("job", "done.json");
  const failed: any = await ctx.host.loadFixture("job", "failed.json");
  const total = done.stages.reduce((n: number, s: any) => n + s.ms, 0);
  let at = QUEUE_MS;
  const stages: Timed[] = done.stages.map((s: any) => {
    const ms = Math.max(1, Math.round((s.ms / total) * JOB_MS));
    const t = { tpl: s as StageTpl, start: at, end: at + ms, ms };
    at += ms;
    return t;
  });
  const failAt = failed.stages.findIndex((s: any) => s.state === "failed");
  return { stages, failAt, failError: failed.error, sessionId: done.session_id ?? DEMO_SESSION_ID };
}

const iso = (ms: number) => new Date(ms).toISOString();

async function jobStatus(ctx: Ctx, jobId: string, t0: number, failed: boolean) {
  const tl = await timeline(ctx);
  const el = ctx.now - t0;
  const failIdx = failed ? tl.failAt : -1;
  const failEnd = failIdx >= 0 ? tl.stages[failIdx]!.end : Infinity;
  const stages = tl.stages.map((s: Timed, i: number) => {
    const base = { id: s.tpl.id, name: s.tpl.name, mcp_tool: s.tpl.mcp_tool, error: null as any, progress: null as any };
    if (failIdx >= 0 && i > failIdx && el >= failEnd)
      return { ...base, state: "skipped", started_at: null, ms: null, tool_calls: [] };
    if (el < s.start) return { ...base, state: "pending", started_at: null, ms: null, tool_calls: [] };
    const started_at = iso(t0 + s.start);
    if (el < s.end) {
      const p = s.tpl.progress;
      const progress = p ? { current: Math.floor(((el - s.start) / s.ms) * p.total), total: p.total } : null;
      return { ...base, state: "running", started_at, ms: null, progress, tool_calls: [] };
    }
    if (i === failIdx) return { ...base, state: "failed", started_at, ms: s.ms, tool_calls: [], error: tl.failError };
    return { ...base, state: "done", started_at, ms: s.ms, progress: s.tpl.progress, tool_calls: s.tpl.tool_calls };
  });
  const end = tl.stages.at(-1)!.end;
  const state = el < QUEUE_MS ? "queued" : el >= failEnd ? "failed" : el >= end ? "done" : "running";
  const finished = state === "done" || state === "failed";
  return {
    job_id: jobId,
    state,
    created_at: iso(t0),
    total_ms: finished ? Math.min(el, state === "failed" ? failEnd : end) : null,
    session_id: state === "done" ? tl.sessionId : null,
    error: state === "failed" ? tl.failError : null,
    stages,
  };
}

/** 事件：每站 start／end，MCP 呼叫在 end 前各一則；最後一則 step_id＝done。只回已經發生、seq 大於 after 的。 */
async function jobEvents(ctx: Ctx, jobId: string, t0: number, failed: boolean, after: number) {
  const tl = await timeline(ctx);
  const failIdx = failed ? tl.failAt : -1;
  const ev: any[] = [];
  const push = (at: number, e: Record<string, unknown>) =>
    ev.push({ at, seq: ev.length + 1, ts: iso(t0 + at), job_id: jobId, ms: null, progress: null, error: null, kind: null, name: null, ok: null, stub: null, ...e });
  tl.stages.forEach((s: Timed, i: number) => {
    const step = { step_id: s.tpl.id, step_name: s.tpl.name.en };
    if (failIdx >= 0 && i > failIdx) {
      push(tl.stages[failIdx]!.end, { ...step, phase: "end", state: "skipped", ms: 0 });
      return;
    }
    if (s.tpl.id !== "upload") push(s.start, { ...step, phase: "start", state: "running" });
    if (i === failIdx) {
      push(s.end, { ...step, phase: "end", state: "failed", ms: s.ms, error: tl.failError });
      return;
    }
    for (const c of s.tpl.tool_calls) push(s.end, { ...step, phase: "mcp_call", state: c.ok ? "done" : "failed", ms: c.ms, kind: c.kind, name: c.name, ok: c.ok, stub: c.stub, error: c.ok ? null : { code: "internal", message: "mcp call failed" } });
    push(s.end, { ...step, phase: "end", state: "done", ms: s.ms });
  });
  const endAt = failIdx >= 0 ? tl.stages[failIdx]!.end : tl.stages.at(-1)!.end;
  push(endAt, { step_id: "done", step_name: "Done", phase: "end", state: failIdx >= 0 ? "failed" : "done", ms: endAt, error: failIdx >= 0 ? tl.failError : null });
  const el = ctx.now - t0;
  return ev.filter((e) => e.at <= el && e.seq > after).map(({ at: _at, ...e }) => e);
}

// ---------------------------------------------------------------- 動態端點

const SPECIAL: Record<string, (ctx: Ctx, req: Request) => Promise<Response>> = {
  async "POST /api/jobs"(ctx, req) {
    if (ctx.scenario === "broken") return brokenResponse(ctx);
    let form: FormData;
    try {
      form = await req.formData();
    } catch {
      return errorResponse("bad_request", "body must be multipart/form-data");
    }
    const video = form.get("video");
    const exercise = form.get("exercise");
    if (!(video instanceof Blob)) return errorResponse("bad_request", "missing file field: video");
    if (typeof exercise !== "string" || exercise === "") return errorResponse("bad_request", "missing field: exercise");
    const userId = form.get("user_id");
    // C1 寫 user_id 必填；mock 為了「隨便一個檔就能試」不擋沒給的，但給了就要合格式
    if (userId !== null && !UserId.safeParse(userId).success)
      return errorResponse("bad_request", "user_id must match ^[a-z0-9_-]{3,64}$");
    const limits: any = await ctx.host.loadFixture("limits", "default.json");
    if (video.size > limits.max_bytes) return errorResponse("too_large", `video is larger than ${limits.max_bytes} bytes`);
    return json({ job_id: makeJobId(ctx.now, ctx.scenario === "failed") }, 202);
  },

  async "GET /api/jobs/{job_id}"(ctx) {
    const id = parseJobId(ctx.params.job_id!);
    if (!id) return ctx.scenario && ctx.route.ep.fixtures.includes(`${ctx.scenario}.json`) ? fixtureResponse(ctx) : errorResponse("not_found", "job not found");
    if (ctx.scenario === "broken") return brokenResponse(ctx);
    return json(await jobStatus(ctx, ctx.params.job_id!, id.t0, id.failed || ctx.scenario === "failed"));
  },

  async "GET /api/jobs/{job_id}/events"(ctx) {
    const raw = ctx.url.searchParams.get("after") ?? "0";
    if (!/^\d+$/.test(raw)) return errorResponse("bad_request", "after must be a non-negative integer");
    const id = parseJobId(ctx.params.job_id!);
    if (!id) return errorResponse("not_found", "job not found");
    if (ctx.scenario === "broken") return brokenResponse(ctx);
    return json(await jobEvents(ctx, ctx.params.job_id!, id.t0, id.failed || ctx.scenario === "failed", Number(raw)));
  },

  async "GET /api/sessions/{session_id}"(ctx) {
    return fixtureResponse(ctx, (s) => {
      const noVideo = ctx.scenario === "no_video";
      s.media = {
        video_url: noVideo ? null : `/api/sessions/${encodeURIComponent(ctx.params.session_id!)}/video`,
        expires_at: noVideo ? null : iso(ctx.now + 7 * 24 * 3600 * 1000),
      };
    });
  },

  async "GET /api/sessions/{session_id}/keyframes/{keyframe_id}"(ctx) {
    if (ctx.scenario === "broken") return brokenResponse(ctx);
    const svg = placeholderSvg(`${ctx.params.session_id} · ${ctx.params.keyframe_id}`);
    return new Response(svg, { status: 200, headers: { "content-type": "image/svg+xml", "cache-control": "no-store", ...CORS } });
  },

  async "GET /api/sessions/{session_id}/video"(ctx, req) {
    if (ctx.scenario === "broken") return brokenResponse(ctx);
    if (ctx.scenario === "no_video") return errorResponse("not_found", "this session has no video");
    const bytes = (await ctx.host.loadAsset?.(ASSET_VIDEO)) ?? null;
    if (!bytes) return errorResponse("not_found", `mock video missing: run npm --prefix contracts run mock:assets (needs ffmpeg)`);
    const head = { "content-type": "video/mp4", "accept-ranges": "bytes", ...CORS };
    const m = /^bytes=(\d*)-(\d*)$/.exec(req.headers.get("range") ?? "");
    if (!m || (m[1] === "" && m[2] === "")) return new Response(bytes, { status: 200, headers: { ...head, "content-length": String(bytes.length) } });
    const size = bytes.length;
    const start = m[1] === "" ? Math.max(0, size - Number(m[2])) : Number(m[1]);
    const end = m[1] === "" || m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
    if (start > end || start >= size)
      return new Response(null, { status: 416, headers: { ...CORS, "content-range": `bytes */${size}` } });
    return new Response(bytes.slice(start, end + 1), {
      status: 206,
      headers: { ...head, "content-range": `bytes ${start}-${end}/${size}`, "content-length": String(end - start + 1) },
    });
  },

  async "PUT /api/users/{user_id}/profile"(ctx, req) {
    if (ctx.scenario === "broken") return brokenResponse(ctx);
    const schema = ctx.host.modules[ctx.route.concept]?.schemas?.[ctx.route.ep.request ?? ""];
    let body: unknown;
    try {
      body = await req.json();
    } catch {
      return errorResponse("bad_request", "body must be JSON");
    }
    const r = schema?.safeParse(body);
    if (!r?.success) {
      const i = r?.error.issues[0];
      return errorResponse("bad_request", i ? `${i.path.join(".") || "body"}: ${i.message}` : "invalid body");
    }
    const userId = ctx.params.user_id!;
    return json({
      user_id: userId,
      ...(r.data as object),
      updated_at: iso(ctx.now),
      is_demo: (DEMO_USERS as readonly string[]).includes(userId),
      is_default: false,
    });
  },
};

/** 占位圖：一張 SVG，顏色由文字決定，中間寫 session 與關鍵幀 id。 */
function placeholderSvg(label: string, w = 480, h = 640) {
  let hash = 0;
  for (const ch of label) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const esc = label.replace(/[<>&"]/g, (c) => `&#${c.charCodeAt(0)};`);
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><rect width="100%" height="100%" fill="hsl(${hash % 360} 45% 35%)"/><text x="50%" y="50%" fill="#fff" font-family="sans-serif" font-size="20" text-anchor="middle">${esc}</text><text x="50%" y="56%" fill="#fff" font-family="sans-serif" font-size="14" text-anchor="middle">mock keyframe</text></svg>`;
}
