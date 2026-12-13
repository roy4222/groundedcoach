/**
 * 即時模式（C1f）：手機和後端之間的訊息。流程、驗證、心跳、續接寫在 `contracts/api.md` 的「即時」一節。
 *
 * - HTTP：建立／查詢／結束即時場次、拿 ICE 伺服器、送 WebRTC offer（整份 SDP，不 trickle）。表見 `liveEndpoints`。
 * - 下行（後端→手機）：`LiveEvent`，一則一個 JSON 文字訊息。WebRTC 走 DataChannel `gc-events`；WebSocket 走同一條連線。
 * - 上行（手機→後端）：`LiveControl`（`ping`、`end_set`），走同一條通道的 JSON 文字。
 *   影像：WebRTC 走媒體軌；WebSocket 一則二進位訊息＝一張 JPEG（沒有前綴）。
 *
 * 即時只報規則算得出的重大錯誤（同一個錯連續 2 下才報，一組最多 3 則）。決策模型一組做完才問，所以事件裡沒有模型機率。
 * 匯出檔與範例目錄叫 live_event（`concept`）；前端 import `@groundedcoach/contracts/live`。
 */
import { z } from "zod";
import {
  type FixtureManifest,
  Count,
  DateTime,
  Id,
  Lang,
  LocalizedText,
  Op,
  Ratio01,
  RepNo,
  SchemaVersion,
  Seconds,
  Slug,
  Str,
  Unit,
} from "./common.ts";
import { UserId } from "./user_profile.ts";

export const concept = "live_event";

/** 瀏覽器建立的 DataChannel 名稱（在 createOffer 之前建，才會在 SDP 裡）。 */
export const DATA_CHANNEL_LABEL = "gc-events";
/** 一組最多幾則重大錯誤提示。前端另外守一次。 */
export const MAX_CUES_PER_SET = 3;
/** 同一個錯至少連續幾下才報。 */
export const CUE_MIN_STREAK = 2;
/** 整份 SDP（收集完 ICE 候選才送）的長度上限。 */
export const MAX_SDP_LEN = 20_000;

/**
 * WebSocket 的關閉碼。這一場結束（送完 `closed` 事件）關的一律 1000。
 * 1009、4408 只是斷線（場次變 disconnected）：GC_LIVE_RESUME_SEC 內可以用同一個 live_id 再連。
 * 1000、4404、4409 不要重連。
 */
export const WS_CLOSE_CODES = {
  1000: "正常關閉：這一場結束，送完 closed 事件後",
  1009: "單則訊息超過 GC_WS_MAX_BYTES",
  4404: "live_id 不存在、過期或那一場已結束",
  4408: "超過 GC_WS_IDLE_SEC 沒收到手機的任何訊息（影格、控制訊息都算）",
  4409: "同一個 live_id 被新連線接走（續接、換傳輸或另一個分頁）：先送 closed（superseded），這一場在新連線上繼續",
} as const;

// ---------------------------------------------------------------- 共用

/** 128 位元隨機值（hex 或 base64url）。建立場次後，接上、查詢、結束都只認它（瀏覽器的 WebSocket 帶不了標頭）。 */
export const LiveId = Id.regex(/^[A-Za-z0-9_-]{16,64}$/, { error: "live_id 要是 16–64 個英數、底線或減號" });

export const Transport = z.enum(["webrtc", "ws"]);

/**
 * 場次狀態。waiting：建立了還沒接上；live：有影格進來；stalled：接著但超過 GC_LIVE_STALL_SEC 沒有影格；
 * disconnected：連線斷了，GC_LIVE_RESUME_SEC 內可用同一個 live_id 續接；closed：結束，不能再接。
 */
export const LiveState = z.enum(["waiting", "live", "stalled", "disconnected", "closed"]);

/**
 * 場次為什麼結束。stopped：手機按停止（DELETE）；superseded：建立了新的一場（`closed` 事件另有一種：
 * 同一個 live_id 被新連線接走，只有舊連線收到，這一場沒結束，見 `Closed`）；idle：超過 GC_LIVE_IDLE_CLOSE_SEC
 * 沒有影格，或斷線超過續接時間；expired：live_id 過期；shutdown：後端重開；error：引擎出錯（之前會先送 error 事件）。
 */
export const CloseReason = z.enum(["stopped", "superseded", "idle", "expired", "shutdown", "error"]);

const StatsShape = {
  /** 這一場收到的影格數（續接不歸零）。 */
  received: Count,
  /** 被較新的影格蓋掉、沒進引擎的數目。 */
  dropped: Count,
  /** 最近幾秒每秒收到幾幀。 */
  fps: z.number().min(0),
};
const statsRule = (s: { received: number; dropped: number }) => s.dropped <= s.received;
const statsMsg = { path: ["dropped"], message: "dropped 不能大於 received" };
export const LiveStats = z.strictObject(StatsShape).refine(statsRule, statsMsg);

// ---------------------------------------------------------------- HTTP

/**
 * POST /api/live/sessions 的 body。
 * `lang`：這一場的報告用哪種語言寫（介面語言），值和上傳的 `lang` 一樣是 en｜zh；選填，沒給用後端預設（GC_LANG）。
 */
export const LiveSessionCreate = z.strictObject({ exercise: Slug, user_id: UserId, lang: Lang.optional() });

/** POST、GET、DELETE /api/live/sessions 的回應。 */
export const LiveSession = z
  .strictObject({
    live_id: LiveId,
    exercise: Slug,
    user_id: UserId,
    state: LiveState,
    /** state 是 closed 才有，其他時候 null。 */
    closed_reason: CloseReason.nullable(),
    /** 目前（或最後一次）接上的傳輸；還沒接過（waiting）是 null。 */
    transport: Transport.nullable(),
    created_at: DateTime,
    /** 過了這個時間 live_id 不能再用來接上或續接。 */
    expires_at: DateTime,
    /** 正在收的是第幾組；一組結束（set_end 或 set_discarded）後加 1。 */
    set: RepNo,
    /** 這一組到現在幾下。 */
    count: Count,
    stats: LiveStats,
  })
  .superRefine((s, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    if ((s.state === "closed") !== (s.closed_reason !== null))
      issue("closed_reason", "state 是 closed 時才有 closed_reason，其他時候填 null");
    if (s.state === "waiting" && s.transport !== null) issue("transport", "waiting（還沒接上）時 transport 填 null");
    if ((s.state === "live" || s.state === "stalled" || s.state === "disconnected") && s.transport === null)
      issue("transport", `state 是 ${s.state} 時要有 transport`);
    if (Date.parse(s.expires_at) <= Date.parse(s.created_at)) issue("expires_at", "expires_at 要晚於 created_at");
  });

const IceUrl = Str.regex(/^(stun|stuns|turn|turns):\S+$/, { error: "要是 stun:、stuns:、turn: 或 turns: 開頭的網址" });

/** 照瀏覽器 RTCIceServer 的形狀，可以原樣交給 RTCPeerConnection。STUN 沒有 username、credential（這兩個鍵是選填的例外）。 */
export const IceServer = z
  .strictObject({ urls: z.array(IceUrl).min(1), username: Id.optional(), credential: Id.optional() })
  .superRefine((s, ctx) => {
    const hasUser = s.username !== undefined;
    if (hasUser !== (s.credential !== undefined))
      ctx.addIssue({ code: "custom", path: ["credential"], message: "username 和 credential 要一起給或一起不給" });
    if (s.urls.some((u) => u.startsWith("turn")) && !hasUser)
      ctx.addIssue({ code: "custom", path: ["urls"], message: "TURN 要有 username 和 credential（後端發的短效憑證）" });
  });

/** GET /api/live/rtc/ice 的回應。TURN 憑證是後端發的短效值，金鑰不進前端；預設只有 STUN。 */
export const IceServers = z
  .strictObject({
    iceServers: z.array(IceServer).min(1),
    /** 短效 TURN 憑證的到期時間；只有 STUN 時 null。 */
    expires_at: DateTime.nullable(),
  })
  .superRefine((r, ctx) => {
    const hasTurn = r.iceServers.some((s) => s.credential !== undefined);
    if (hasTurn !== (r.expires_at !== null))
      ctx.addIssue({ code: "custom", path: ["expires_at"], message: "有 TURN 憑證時才有 expires_at，只有 STUN 時填 null" });
  });

/** 整份 SDP。aiortc 不支援 trickle：瀏覽器等 ICE 收集完（iceGatheringState 是 complete）才送。 */
const Sdp = z
  .string()
  .max(MAX_SDP_LEN, { error: `SDP 超過 ${MAX_SDP_LEN} 字` })
  .regex(/^v=0\r?\n/, { error: "SDP 要以 v=0 開頭" })
  .regex(/^(?![\s\S]*base64,)/, { error: "不能放影像或 base64 資料" });

/** POST /api/live/rtc/offer 的 body。rotate：畫面要轉幾度才正（aiortc 收不到方向資訊，保險用）；不用轉填 null。 */
export const RtcOffer = z.strictObject({
  live_id: LiveId,
  type: z.literal("offer"),
  // 不用 m 旗標：JSON Schema 的 pattern 沒有旗標，匯出時會被丟掉
  sdp: Sdp.regex(/(^|\n)a=candidate:/, { error: "offer 裡沒有 a=candidate：要等 ICE 收集完再送整份（不支援 trickle）" }),
  rotate: z.union([z.literal(0), z.literal(90), z.literal(180), z.literal(270)]).nullable(),
});

/** POST /api/live/rtc/offer 的回應。 */
export const RtcAnswer = z.strictObject({ type: z.literal("answer"), sdp: Sdp });

// ---------------------------------------------------------------- 上行控制

/** 手機每 10 秒送一次；後端回 pong（原樣帶回 t_client，手機可以算來回時間）。 */
const Ping = z.strictObject({ type: z.literal("ping"), t_client: z.number().min(0) });
/** 手機要這一組現在結束。重複送只算一次。 */
const EndSet = z.strictObject({ type: z.literal("end_set") });
export const LiveControl = z.discriminatedUnion("type", [Ping, EndSet]);

// ---------------------------------------------------------------- 下行事件

/**
 * 每則事件都有：seq（這一場從 1 起，每則加 1，續接後接著編；斷線期間的事件不補送）、
 * t（從建立場次起算的秒數，後端時鐘）。
 */
const base = <T extends string>(type: T) => ({ type: z.literal(type), seq: z.int().min(1), t: Seconds });

/** 延遲量測（GC_LIVE_TIMING=1 才有，其他時候 null）：這一幀收到、姿勢算完、事件送出的時間，同 t 的時間軸。 */
export const Timing = z
  .strictObject({ t_recv: Seconds, t_pose_done: Seconds, t_emit: Seconds })
  .refine((x) => x.t_recv <= x.t_pose_done && x.t_pose_done <= x.t_emit, {
    message: "timing 要照 t_recv ≤ t_pose_done ≤ t_emit",
  });

/** 接上（或續接）後第一則。前端收到它才進 live；續接時 resumed 是 true，set、count 是目前的值。 */
const Hello = z
  .strictObject({
    ...base("hello"),
    live_id: LiveId,
    exercise: Slug,
    transport: Transport,
    resumed: z.boolean(),
    set: RepNo,
    count: Count,
    schema_version: SchemaVersion,
  })
  .refine((h) => h.resumed || (h.set === 1 && h.count === 0), {
    path: ["resumed"],
    message: "第一次接上（resumed 是 false）時 set 是 1、count 是 0",
  });

/** 這一組多算了一下；count 從 1 起、每則加 1。 */
const RepCounted = z.strictObject({ ...base("rep_counted"), set: RepNo, count: RepNo, timing: Timing.nullable() });

const breaks = (v: number, op: z.infer<typeof Op>, t: number) =>
  op === ">" ? v > t : op === "<" ? v < t : op === ">=" ? v >= t : v <= t;

/**
 * 重大錯誤提示（規則算的，D14b 產生）。根據（每句建議有數據）攤平在最外層，不另包物件：
 * reps＝連續犯同一個錯的那幾下；feature、op、threshold、value、unit＝觸發的那個條件（主條件或 or 條件）、
 * 觸發那一下量到的值與單位。rep＝觸發的那一下（reps 的最後一個）；n_in_set＝這一組的第幾則（1 到 3）。
 */
const Cue = z
  .strictObject({
    ...base("cue"),
    set: RepNo,
    reps: z.array(RepNo).min(CUE_MIN_STREAK, { error: `同一個錯要連續 ${CUE_MIN_STREAK} 下才報：reps 至少 ${CUE_MIN_STREAK} 個` }),
    /** 目前即時只報 major；要加等級開合約變更（只加不改）。 */
    severity: z.enum(["major"]),
    rule_id: Slug,
    feature: Id,
    op: Op,
    threshold: z.number(),
    value: z.number(),
    unit: Unit,
    /** 給人看的一句話（規則檔的訊息原文，不經 LLM）；前端照介面語言選。 */
    text: LocalizedText,
    rep: RepNo,
    n_in_set: z.int().min(1).max(MAX_CUES_PER_SET, {
      error: `一組最多 ${MAX_CUES_PER_SET} 則重大錯誤提示：n_in_set 不能超過 ${MAX_CUES_PER_SET}`,
    }),
    timing: Timing.nullable(),
  })
  .refine((c) => c.reps.every((r, i) => i === 0 || r === c.reps[i - 1]! + 1), {
    path: ["reps"],
    message: "reps 要是連續的幾下、由小到大",
  })
  .refine((c) => breaks(c.value, c.op, c.threshold), {
    path: ["value"],
    message: "value 要照 op 超過 threshold（規則真的觸發了才報）",
  })
  .refine((c) => c.reps.at(-1) === c.rep, {
    path: ["rep"],
    message: "rep 要是 reps 的最後一下（觸發的那一下）",
  });

/**
 * 被擋下沒報的提示（事後報告可以補講）。同一條規則、同一個原因合成一筆，reps 由小到大。
 * reason：set_limit 這一組滿 3 則；below_min_hits 沒連續 2 下；not_major 不是重大的規則；duplicate 這一組報過了；
 * unknown_rule 標準裡查不到；view_mismatch 這個視角不適用；unobservable 部位沒入鏡；no_value 沒量到數值；
 * stale 偵測到時已超過 GC_LIVE_CUE_MAX_LAG_SEC。
 */
export const SuppressedCue = z
  .strictObject({
    rule_id: Id,
    reason: z.enum([
      "set_limit",
      "below_min_hits",
      "not_major",
      "duplicate",
      "unknown_rule",
      "view_mismatch",
      "unobservable",
      "no_value",
      "stale",
    ]),
    reps: z.array(RepNo).min(1),
  })
  .refine((s) => s.reps.every((r, i) => i === 0 || r > s.reps[i - 1]!), {
    path: ["reps"],
    message: "reps 要由小到大、不重複",
  });

/**
 * 17 點，COCO 順序（common.ts 的 KEYPOINT_NAMES），每點 [y, x, score]，y／x 是畫面相對座標 0–1。
 * 關節出畫面時姿勢模型會給略小於 0 或大於 1 的值：後端送出前要夾到 0–1。給疊圖用，前端不靠它計次。
 */
const Keypoints = z.strictObject({
  ...base("keypoints"),
  kp: z.array(z.tuple([Ratio01, Ratio01, Ratio01])).length(17, { error: "kp 要剛好 17 點" }),
  timing: Timing.nullable(),
});

/**
 * 一組結束並存成一場。reason：idle＝GC_LIVE_SET_END_SEC 秒沒有新的一下；end_set＝手機要求；closed＝場次結束時收尾。
 * cues_suppressed：這一組被擋下的提示（沒有就是空陣列）。
 */
const SetEnd = z.strictObject({
  ...base("set_end"),
  set: RepNo,
  count: RepNo,
  session_id: Id,
  reason: z.enum(["idle", "end_set", "closed"]),
  cues_suppressed: z.array(SuppressedCue),
});

/** 那一組的事後報告好了：用 GET /api/sessions/{session_id} 拿。 */
const ReportReady = z.strictObject({ ...base("report_ready"), set: RepNo, session_id: Id });

/** 這一組不存檔。no_reps：一下都沒算到（例：沒人入鏡）；too_few_reps：少於 GC_LIVE_MIN_REPS。 */
const SetDiscarded = z
  .strictObject({
    ...base("set_discarded"),
    set: RepNo,
    count: Count,
    reason: z.enum(["no_reps", "too_few_reps"]),
  })
  .refine((d) => (d.reason === "no_reps") === (d.count === 0), {
    path: ["reason"],
    message: "count 是 0 時 reason 是 no_reps，有算到時是 too_few_reps",
  });

/** 接著但超過 GC_LIVE_STALL_SEC 沒收到影格；idle_sec＝距離上一幀幾秒。影格回來就照常送事件，沒有另外的恢復事件。 */
const Stalled = z.strictObject({ ...base("stalled"), idle_sec: Seconds });

/**
 * 這條連線不會再有事件，手機不要重連。通常是這一場結束，live_id 也不能再用。
 * 例外：同一個 live_id 被新連線接走（續接、換傳輸或另一個分頁）時，舊連線收到 superseded，這一場在新連線上繼續
 * （WebSocket 接著用關閉碼 4409）。兩種 superseded 手機的做法一樣：停在這條連線、不重連；
 * 要知道這一場還在不在，用 GET /api/live/sessions/{live_id} 看 state。
 */
const Closed = z.strictObject({ ...base("closed"), reason: CloseReason });

/** 收幀統計；後端至少每 15 秒送一則，也當心跳。 */
const Stats = z.strictObject({ ...base("stats"), ...StatsShape }).refine(statsRule, statsMsg);

/** 回手機的 ping。 */
const Pong = z.strictObject({ ...base("pong"), t_client: z.number().min(0) });

/**
 * 不致命的錯誤，連線不斷。bad_frame：二進位不是 JPEG，這一幀丟掉；bad_message：上行文字不是合法的 LiveControl；
 * engine_error：引擎出錯，接著會送 closed（error）。
 */
const LiveError = z.strictObject({
  ...base("error"),
  code: z.enum(["bad_frame", "bad_message", "engine_error"]),
  message: Str,
});

export const LiveEvent = z
  .discriminatedUnion("type", [
    Hello,
    RepCounted,
    Cue,
    Keypoints,
    SetEnd,
    ReportReady,
    SetDiscarded,
    Stalled,
    Closed,
    Stats,
    Pong,
    LiveError,
  ])
  .meta({ id: "LiveEvent" });

export type LiveEvent = z.infer<typeof LiveEvent>;
export type LiveEventType = LiveEvent["type"];
export type LiveControl = z.infer<typeof LiveControl>;

/**
 * 一段事件時間軸（範例檔、前端假傳輸重播、後端測試錄下來的序列），是一支手機看到的：斷線後自己續接也算同一段；
 * 換連線時舊連線還開著，就是 closed（superseded）後緊接續接的 hello。跨則的規則：
 * 第一則是 hello；seq 遞增、t 不倒退；closed 之後沒有事件（只有上面那個例外）；續接的 hello 是同一場（live_id、exercise 相同）；
 * 每一組的 count 從 1 起每則加 1，提示不超過 3 則、n_in_set 照順序、只指已算到的下；set_end、set_discarded 的 count 等於那一組算到的；
 * 一組結束後下一組的編號加 1；續接的 hello 帶目前的 set、count；report_ready 的 session_id 要是那一組 set_end 給的。
 */
export const LiveEventTimeline = z
  .array(LiveEvent)
  .min(1)
  .superRefine((list, ctx) => {
    const issue = (i: number, key: string, message: string) => ctx.addIssue({ code: "custom", path: [i, key], message });
    let set = 1;
    let count = 0;
    let cues = 0;
    let closedAt = -1;
    /** 上一個 closed 是 superseded：同一支手機換了連線，緊接著可以是續接的 hello。 */
    let handover = false;
    const first = list[0]?.type === "hello" ? list[0] : null;
    const saved = new Map<number, string>();
    list.forEach((e, i) => {
      const prev = list[i - 1];
      if (i === 0 && e.type !== "hello") issue(i, "type", "第一則要是 hello");
      if (prev && e.seq <= prev.seq) issue(i, "seq", `seq 要遞增：前一則是 ${prev.seq}，這則是 ${e.seq}`);
      if (prev && e.t < prev.t) issue(i, "t", `t 不能倒退：前一則是 ${prev.t}，這則是 ${e.t}`);
      const resumesAfterHandover = handover && e.type === "hello" && i === closedAt + 1;
      if (closedAt >= 0 && !resumesAfterHandover) issue(i, "type", `第 ${closedAt} 則已經 closed，之後不能再有事件`);
      if (resumesAfterHandover) {
        closedAt = -1;
        handover = false;
      }
      const sameSet = (s: number) => {
        if (s !== set) issue(i, "set", `現在是第 ${set} 組，這則寫第 ${s} 組`);
      };
      switch (e.type) {
        case "hello":
          if (i === 0) {
            set = e.set;
            count = e.count;
          } else {
            if (!e.resumed) issue(i, "resumed", "中途的 hello 是續接，resumed 要是 true");
            if (first && (e.live_id !== first.live_id || e.exercise !== first.exercise))
              issue(i, "live_id", "續接的 hello 要是同一場：live_id、exercise 要和第一則一樣");
            if (e.set !== set || e.count !== count)
              issue(i, "count", `續接的 hello 要帶目前的值：第 ${set} 組 ${count} 下，這則是第 ${e.set} 組 ${e.count} 下`);
          }
          break;
        case "rep_counted":
          sameSet(e.set);
          if (e.count !== count + 1) issue(i, "count", `count 要接著上一則加 1：上一則是 ${count}，這則是 ${e.count}`);
          count = e.count;
          break;
        case "cue":
          sameSet(e.set);
          cues++;
          if (cues > MAX_CUES_PER_SET) issue(i, "type", `第 ${set} 組的重大錯誤提示超過 ${MAX_CUES_PER_SET} 則`);
          if (e.n_in_set !== cues) issue(i, "n_in_set", `n_in_set 要是這一組的第幾則：應該是 ${cues}，這則寫 ${e.n_in_set}`);
          if (e.rep > count) issue(i, "rep", `提示指到第 ${e.rep} 下，這一組才算到 ${count} 下`);
          break;
        case "set_end":
        case "set_discarded":
          sameSet(e.set);
          if (e.count !== count) issue(i, "count", `${e.type} 的 count 要等於這一組算到的 ${count} 下`);
          if (e.type === "set_end") {
            saved.set(e.set, e.session_id);
            e.cues_suppressed.forEach((x, k) => {
              if (x.reps.at(-1)! > count)
                ctx.addIssue({ code: "custom", path: [i, "cues_suppressed", k, "reps"], message: `指到第 ${x.reps.at(-1)} 下，這一組才算到 ${count} 下` });
            });
          }
          set = e.set + 1;
          count = 0;
          cues = 0;
          break;
        case "report_ready":
          if (saved.get(e.set) !== e.session_id)
            issue(i, "session_id", `第 ${e.set} 組沒有 session_id 是 ${e.session_id} 的 set_end`);
          break;
        case "closed":
          closedAt = i;
          handover = e.reason === "superseded";
          break;
      }
    });
  });

// ---------------------------------------------------------------- 端點表

/**
 * 即時端點。不放進 `endpoints`：api:check、mock 是無狀態的 HTTP 探測，即時端點要先建立場次、靠 live_id 串起來，
 * 還有 WebSocket，探不了。auth：demo_code＝要帶 Authorization: Bearer <示範碼>；live_id＝只認 live_id。
 */
export type LiveEndpoint = {
  method: "GET" | "POST" | "DELETE" | "WS";
  path: string;
  /** 成功時的 HTTP 狀態碼（WS 是 101）。 */
  status: number;
  auth: "demo_code" | "live_id";
  /** 請求 body（WS 是上行文字訊息）用哪個 schema；沒有 body 是 null。 */
  request: string | null;
  /** 回應（WS 是下行事件）用哪個 schema。 */
  response: string;
  /** 回應的範例檔（相對 `fixtures/live_event/`）。 */
  fixtures: string[];
  note: string;
};

export const liveEndpoints: LiveEndpoint[] = [
  {
    method: "POST",
    path: "/api/live/sessions",
    status: 201,
    auth: "demo_code",
    request: "LiveSessionCreate",
    response: "LiveSession",
    fixtures: ["session_created.json"],
    note: "同時只有一場：已有一場時，舊的那場收到 closed（superseded）後關掉",
  },
  {
    method: "GET",
    path: "/api/live/sessions/{live_id}",
    status: 200,
    auth: "live_id",
    request: null,
    response: "LiveSession",
    fixtures: ["session_live.json"],
    note: "狀態、這一組幾下、收幀數、每秒幀數、丟幀數；不存在或過期回 404 not_found",
  },
  {
    method: "DELETE",
    path: "/api/live/sessions/{live_id}",
    status: 200,
    auth: "live_id",
    request: null,
    response: "LiveSession",
    fixtures: ["session_closed.json"],
    note: "結束這一場（closed_reason 是 stopped）；這一組有算到就照 set_end 收尾",
  },
  {
    method: "GET",
    path: "/api/live/rtc/ice",
    status: 200,
    auth: "demo_code",
    request: null,
    response: "IceServers",
    fixtures: ["ice_stun_only.json", "ice_with_turn.json"],
    note: "預設只有 STUN；TURN 憑證由後端發短效的",
  },
  {
    method: "POST",
    path: "/api/live/rtc/offer",
    status: 200,
    auth: "live_id",
    request: "RtcOffer",
    response: "RtcAnswer",
    fixtures: ["rtc_answer.json"],
    note: "body 帶 live_id；不存在或過期回 404 not_found",
  },
  {
    method: "WS",
    path: "/api/live/ws?live_id={live_id}",
    status: 101,
    auth: "live_id",
    request: "LiveControl",
    response: "LiveEvent",
    fixtures: ["bicep_curl_10reps.json", "ws_resume_discarded.json"],
    note: "上行二進位＝一張 JPEG；live_id 不對關閉碼 4404，其他關閉碼見 WS_CLOSE_CODES",
  },
];

export const schemas = {
  LiveEvent,
  LiveEventTimeline,
  LiveControl,
  LiveSessionCreate,
  LiveSession,
  IceServers,
  RtcOffer,
  RtcAnswer,
};

/** 匯出檔頂層 $ref 到 LiveEvent：後端送每一則事件前可以直接用整個檔驗。 */
export const contractNames = { live_event: "LiveEvent" };

export const fixtures: FixtureManifest = {
  "bicep_curl_10reps.json": "LiveEventTimeline",
  "ws_resume_discarded.json": "LiveEventTimeline",
  "session_create.json": "LiveSessionCreate",
  "session_create_zh.json": "LiveSessionCreate",
  "session_created.json": "LiveSession",
  "session_live.json": "LiveSession",
  "session_closed.json": "LiveSession",
  "ice_stun_only.json": "IceServers",
  "ice_with_turn.json": "IceServers",
  "rtc_offer.json": "RtcOffer",
  "rtc_answer.json": "RtcAnswer",
  "control_ping.json": "LiveControl",
  "control_end_set.json": "LiveControl",
  "invalid/unknown_event_type.json": { schema: "LiveEventTimeline", expect: "$[5].type: Invalid discriminator value" },
  "invalid/cues_over_limit.json": { schema: "LiveEventTimeline", expect: "$[9].n_in_set: 一組最多 3 則重大錯誤提示" },
  "invalid/keypoints_16_points.json": { schema: "LiveEvent", expect: "$.kp: kp 要剛好 17 點" },
  "invalid/cue_single_rep.json": { schema: "LiveEvent", expect: "同一個錯要連續 2 下才報" },
  "invalid/cue_with_probability.json": { schema: "LiveEvent", expect: 'Unrecognized key: "probability"' },
  "invalid/suppressed_bad_reason.json": { schema: "LiveEvent", expect: "$.cues_suppressed[0].reason: Invalid option" },
  "invalid/rep_count_skips.json": { schema: "LiveEventTimeline", expect: "count 要接著上一則加 1" },
  "invalid/ice_turn_without_credential.json": { schema: "IceServers", expect: "TURN 要有 username 和 credential" },
  "invalid/offer_without_candidates.json": { schema: "RtcOffer", expect: "要等 ICE 收集完再送整份" },
  "invalid/session_create_bad_lang.json": { schema: "LiveSessionCreate", expect: "$.lang: Invalid option" },
};
