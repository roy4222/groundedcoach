/**
 * 即時的 mock（C1f；mock 模式與 e2e 用，真後端在 Pi）。合約的 mock 不做即時端點（要靠 live_id 串起來），所以另寫：
 * - `POST /api/live/sessions`：建立場次，回 201 LiveSession（waiting）。同時只有一場：舊的那場收到 closed（superseded）。
 * - `GET`／`DELETE /api/live/sessions/{live_id}`：查詢／結束（這一組有算到就先送 set_end）。
 * - `WS /api/live/ws?live_id=`：先送 hello（續接時 resumed、帶目前的組數與次數）。每收 FRAMES_PER_REP 張 JPEG
 *   送一個 rep_counted 和一則 stats；ping 回 pong；end_set 收尾這一組；不是 JPEG 回 error（bad_frame）。
 *   live_id 不對用關閉碼 4404；同一個 live_id 又接上，舊連線收到 closed（superseded）、關閉碼 4409。
 * 每則事件、每個回應送出前都用合約驗過。場次記在這個 Worker 的記憶體裡（mock 用，重開就沒了）。
 * Worker 原生支援 WebSocket（WebSocketPair），不用另起伺服器。
 */
import { SCHEMA_VERSION } from "../../../contracts/src/common.ts";
import { LiveControl, LiveEvent, LiveSession, LiveSessionCreate } from "../../../contracts/src/live.ts";

export const FRAMES_PER_REP = 10;
const TTL_MS = 10 * 60_000;
const FPS_WINDOW_MS = 2000;

type Live = {
  live_id: string;
  exercise: string;
  user_id: string;
  created: number;
  state: "waiting" | "live" | "disconnected" | "closed";
  closed_reason: "stopped" | "superseded" | null;
  transport: "ws" | null;
  set: number;
  count: number;
  received: number;
  dropped: number;
  seq: number;
  frameTimes: number[];
  socket: WebSocket | null;
};

const lives = new Map<string, Live>();

const fail = (status: number, code: string, message: string) => Response.json({ error: { code, message } }, { status });

function fps(live: Live): number {
  const now = Date.now();
  live.frameTimes = live.frameTimes.filter((t) => now - t <= FPS_WINDOW_MS);
  return live.frameTimes.length / (FPS_WINDOW_MS / 1000);
}

function view(live: Live) {
  return LiveSession.parse({
    live_id: live.live_id,
    exercise: live.exercise,
    user_id: live.user_id,
    state: live.state,
    closed_reason: live.closed_reason,
    transport: live.transport,
    created_at: new Date(live.created).toISOString(),
    expires_at: new Date(live.created + TTL_MS).toISOString(),
    set: live.set,
    count: live.count,
    stats: { received: live.received, dropped: live.dropped, fps: fps(live) },
  });
}

/** 補上 seq、t，照合約驗過才送。 */
function emit(live: Live, ws: WebSocket | null, body: Record<string, unknown>) {
  const event = LiveEvent.parse({ ...body, seq: (live.seq += 1), t: (Date.now() - live.created) / 1000 });
  ws?.send(JSON.stringify(event));
}

/** 這一組收尾：有算到存成一場（set_end），一下都沒有就不存（set_discarded）；下一組從 0 開始。 */
function finishSet(live: Live, reason: "end_set" | "closed") {
  const { set, count } = live;
  if (count > 0)
    emit(live, live.socket, {
      type: "set_end",
      set,
      count,
      session_id: `mock-live-${live.live_id.slice(0, 8)}-${set}`,
      reason,
      cues_suppressed: [],
    });
  else emit(live, live.socket, { type: "set_discarded", set, count, reason: "no_reps" });
  live.set += 1;
  live.count = 0;
}

function close(live: Live, reason: "stopped" | "superseded") {
  if (live.state === "closed") return;
  emit(live, live.socket, { type: "closed", reason });
  live.socket?.close(1000, reason);
  live.socket = null;
  live.state = "closed";
  live.closed_reason = reason;
  lives.delete(live.live_id);
}

async function create(request: Request): Promise<Response> {
  const body = LiveSessionCreate.safeParse(await request.json().catch(() => null));
  if (!body.success) return fail(400, "bad_request", body.error.issues.map((i) => i.message).join("; "));
  for (const old of lives.values()) close(old, "superseded");
  const live: Live = {
    ...body.data,
    live_id: crypto.randomUUID().replaceAll("-", ""),
    created: Date.now(),
    state: "waiting",
    closed_reason: null,
    transport: null,
    set: 1,
    count: 0,
    received: 0,
    dropped: 0,
    seq: 0,
    frameTimes: [],
    socket: null,
  };
  lives.set(live.live_id, live);
  return Response.json(view(live), { status: 201 });
}

function find(liveId: string | null): Live | null {
  const live = liveId ? lives.get(liveId) : undefined;
  return live && live.state !== "closed" && Date.now() - live.created < TTL_MS ? live : null;
}

function connect(request: Request, liveId: string | null): Response {
  if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket")
    return fail(426, "bad_request", "expected a websocket upgrade");
  const { 0: client, 1: server } = new WebSocketPair();
  server.accept();
  const live = find(liveId);
  if (!live) {
    server.close(4404, "live_id not found");
    return new Response(null, { status: 101, webSocket: client });
  }
  if (live.socket) {
    emit(live, live.socket, { type: "closed", reason: "superseded" });
    live.socket.close(4409, "superseded");
  }
  const resumed = live.transport !== null;
  live.socket = server;
  live.transport = "ws";
  live.state = "live";
  const { live_id, exercise, set, count } = live;
  emit(live, server, { type: "hello", live_id, exercise, transport: "ws", resumed, set, count, schema_version: SCHEMA_VERSION });

  const onText = (text: string) => {
    let parsed;
    try {
      parsed = LiveControl.safeParse(JSON.parse(text));
    } catch {
      parsed = null;
    }
    if (!parsed?.success) return emit(live, server, { type: "error", code: "bad_message", message: "not a LiveControl message" });
    if (parsed.data.type === "ping") emit(live, server, { type: "pong", t_client: parsed.data.t_client });
    else finishSet(live, "end_set");
  };
  const onFrame = async (data: ArrayBuffer | Blob) => {
    // 正式的 Workers 給 ArrayBuffer；本機 dev（miniflare）給 Blob
    const head = new Uint8Array(data instanceof Blob ? await data.slice(0, 2).arrayBuffer() : data.slice(0, 2));
    if (head[0] !== 0xff || head[1] !== 0xd8)
      return emit(live, server, { type: "error", code: "bad_frame", message: "binary message is not a JPEG; frame dropped" });
    live.received += 1;
    live.frameTimes.push(Date.now());
    if (live.received % FRAMES_PER_REP !== 0) return;
    live.count += 1;
    emit(live, server, { type: "rep_counted", set: live.set, count: live.count, timing: null });
    emit(live, server, { type: "stats", received: live.received, dropped: live.dropped, fps: fps(live) });
  };
  // 照收到的順序一則一則處理（讀 Blob 是非同步的）；一則出錯不影響後面的
  let queue = Promise.resolve();
  server.addEventListener("message", ({ data }) => {
    if (live.socket !== server) return;
    const message = data as string | ArrayBuffer | Blob;
    queue = queue.then(() => (typeof message === "string" ? onText(message) : onFrame(message))).catch(() => {});
  });
  server.addEventListener("close", () => {
    if (live.socket !== server) return;
    live.socket = null;
    if (live.state === "live") live.state = "disconnected";
  });

  return new Response(null, { status: 101, webSocket: client });
}

export async function liveMock(request: Request): Promise<Response> {
  const url = new URL(request.url);
  if (url.pathname === "/api/live/ws") return connect(request, url.searchParams.get("live_id"));
  if (url.pathname === "/api/live/sessions" && request.method === "POST") return create(request);
  const match = /^\/api\/live\/sessions\/([^/]+)$/.exec(url.pathname);
  if (!match) return fail(404, "not_found", `no mock for ${request.method} ${url.pathname}`);
  const live = find(decodeURIComponent(match[1]!));
  if (!live) return fail(404, "not_found", "live_id not found or closed");
  if (request.method === "GET") return Response.json(view(live));
  if (request.method === "DELETE") {
    if (live.count > 0) finishSet(live, "closed");
    close(live, "stopped");
    return Response.json(view(live));
  }
  return fail(405, "method_not_allowed", `${request.method} not allowed`);
}
