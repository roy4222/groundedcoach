/**
 * 即時頁每一下問決策模型（ROY-781 prototype）：`POST /api/live/reps` 的請求 meta 與回應。
 * 設計：`experiments/X18_live_judge/DESIGN.md` §3.2；後端：`src/groundedcoach/api/routes/live_reps.py`。
 *
 * 請求是 `multipart/form-data`，part 名只收四個：
 * - `meta`：`LiveRepMeta` 的 JSON 字串（一般欄位或 application/json 檔都收），≤ 8 KB。
 * - `bottom`（必填）、`mid`、`top`（選填）：這一下的關鍵幀，JPEG 或 PNG，每張 ≤ 300,000 bytes、每邊 256–1568 px。
 * 整個請求 ≤ 1,000,000 bytes（`GC_LIVE_REP_MAX_BYTES`）。要帶示範碼（`GC_API_OPEN=1` 或 `GC_API_NO_CODE=1` 時不用）。
 *
 * 後端存圖、經 MCP 依序呼叫 `judge_ask_live_rep`、`verifier_check_rep`，回 `LiveRepResult`。
 * 模型失敗（逾時、出錯、看不到）也回 200：`model.judgeable` 是 false、`reason` 寫原因，`checks` 只靠規則。
 * 錯誤（`{error:{code,message}}`，代碼見 `errors.ts`）：`LIVE_REP_ERRORS`。
 *
 * 分兩段送（ROY-796，`meta.phase`；不給＝上面一次做完，舊前端照樣能用）：
 * - `peak`：動作到位（最高點）就送 `bottom`（必填）、`mid`、`top`；`rules` 可不給、空陣列或目前知道的幾條（用不到）。
 *   後端只問模型（`judge_ask_live_rep`），結果暫存 `peak_ttl_s` 秒，回 `LiveRepPeak`（沒有 checks）。算進三個上限。
 * - `final`：這一下結算時只送 `meta`（最終的 `rules`，**不帶圖**，帶了回 400）。後端拿同一下（set_key＋rep＋exercise）
 *   peak 的模型結果，peak 還在跑就等（最多 `GC_LIVE_JUDGE_TIMEOUT_S`），再查核（`verifier_check_rep`），回 `LiveRepResult`。
 *   沒有 peak（沒送、過期、被擠掉）→ `model.reason` 是 `no_peak`；等不到 → `timeout`；都只靠規則。
 *   不呼叫模型：不算每組、不佔同時名額，每分鐘另外一個窗（數字同 `per_min`）。
 * 稽核照舊每一下兩列：peak 寫 `judge_ask_live_rep`、final 寫 `verifier_check_rep`，`job_id` 都是 `web-<set_key>`。
 *
 * 不放進 `endpoints`：這個端點要 `GC_LIVE_JUDGE=on` 才開，而且會真的呼叫付費模型，api:check、mock 不打它。
 */
import { z } from "zod";
import { type FixtureManifest, Count, Id, Ms, RepNo, Slug, View } from "./common.ts";
import type { ErrorCode } from "./errors.ts";
import { CheckRow } from "./report.ts";

/** 後端的上限（預設值；環境變數可調的寫在括號）。前端照這些數字先擋，省一次來回。 */
export const LIVE_REP_LIMITS = {
  /** 整個請求（GC_LIVE_REP_MAX_BYTES）。 */
  max_bytes: 1_000_000,
  meta_max_bytes: 8192,
  image_max_bytes: 300_000,
  min_side: 256,
  max_side: 1568,
  max_rules: 16,
  max_rep: 999,
  /**
   * 每個示範碼（沒帶碼時每個來源位址）每分鐘幾下（GC_RATE_LIVE_REPS_PER_MIN）：會問模型的請求（不給 phase、peak）一個窗；
   * phase final 另一個窗，數字一樣（一下最多一次 peak＋一次 final，合在一起算會把每分鐘能做的下數砍半）。
   */
  per_min: 40,
  /** 同一個 set_key 最多幾個請求（GC_LIVE_JUDGE_MAX_REPS）；算請求次數，同一下重送也算一次。phase final 不算。 */
  per_set: 30,
  /** 整個後端同時在問的下數（GC_LIVE_JUDGE_CONCURRENCY），滿了回 503，不排隊。peak 佔到模型問完；final 不佔。 */
  concurrency: 4,
  /** peak 的模型結果暫存幾秒（從 peak 開始問起算）；final 要在這之內送到。 */
  peak_ttl_s: 60,
} as const;

/** `meta.phase`（ROY-796）：不給＝一次做完；peak＝最高點先送幀、只問模型；final＝結算時送最終規則、只查核。 */
export const LiveRepPhase = z.enum(["peak", "final"]);

/** 這個端點會回的錯誤（狀態碼 → 代碼）。三個上限在驗圖之前先查（滿了不解碼）。每分鐘、每組、同時三個上限在 GC_API_OPEN=1、GC_API_NO_CODE=1 時照樣有效（擋費用）。 */
export const LIVE_REP_ERRORS = [
  {
    status: 400,
    code: "bad_request",
    when: "part 名不對、重複、少 meta；不給 phase 或 peak 少 bottom；final 帶了圖或少 rules；phase 不認得；meta 格式不對",
  },
  { status: 401, code: "unauthorized", when: "守門要碼時（沒設 GC_API_OPEN、GC_API_NO_CODE）沒帶或帶錯示範碼" },
  { status: 404, code: "not_found", when: "GC_LIVE_JUDGE 沒開" },
  { status: 413, code: "too_large", when: "整個請求超過 max_bytes" },
  { status: 415, code: "unsupported_media_type", when: "不是 multipart/form-data" },
  { status: 422, code: "bad_image", when: "不是 JPEG／PNG、檔頭讀不出寬高、單張太大、任一邊不在 256–1568 px（解碼前先看檔頭）、解不開" },
  { status: 429, code: "rate_limited", when: "每分鐘超過 per_min（final 另一個窗）；附 Retry-After" },
  { status: 429, code: "set_cap", when: "同一個 set_key 超過 per_set（final 不算）" },
  { status: 500, code: "internal", when: "後端設定壞了、關鍵幀寫不進去（不扣額度），或 verifier 出錯" },
  { status: 503, code: "busy", when: "同時在問的下數滿了，這一下略過；附 Retry-After: 1" },
] as const satisfies readonly { status: number; code: ErrorCode; when: string }[];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** 瀏覽器每組產生一個 UUID；後端的 session_id（關鍵幀資料夾、稽核的 job_id）是 `web-<set_key>`。 */
export const SetKey = Id.regex(/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/, {
  error: "set_key 要是 UUID（8-4-4-4-12 個十六進位字）",
});

/** 瀏覽器規則引擎這一下的一條結果，已換成後端的規則 id（rules.json 的 form_checks[].id）。 */
export const LiveRepRule = z.strictObject({
  rule_id: Slug,
  /** 量到的值（單位同後端規則的特徵）；量不到填 null。 */
  value: z.number().nullable(),
  /** 瀏覽器有沒有標這條。value 是 null 而且 false ⇒ 後端記成看不到（unobservable）。 */
  flagged: z.boolean(),
});

/** multipart 的 `meta` part。 */
export const LiveRepMeta = z
  .strictObject({
    set_key: SetKey,
    exercise: Slug,
    rep: RepNo.max(LIVE_REP_LIMITS.max_rep),
    /** 拍攝角度；不給、null 或 unknown＝後端不濾題（正面才適用的題目也會問）。 */
    view: View.nullable().optional(),
    /** 不給或 final：1–16 條（最終的規則結果）。peak：可不給、0–16 條（後端不用，送了照樣驗）。 */
    rules: z.array(LiveRepRule).max(LIVE_REP_LIMITS.max_rules).optional(),
    /** ROY-796：不給＝一次做完（要帶圖和 rules）。不能是 null。 */
    phase: LiveRepPhase.optional(),
  })
  .superRefine((m, ctx) => {
    if (m.phase !== "peak" && (m.rules === undefined || m.rules.length < 1))
      ctx.addIssue({ code: "custom", path: ["rules"], message: "不給 phase 或 phase 是 final 時要有 rules（1–16 條）" });
    const seen = new Set<string>();
    (m.rules ?? []).forEach((r, i) => {
      if (seen.has(r.rule_id))
        ctx.addIssue({ code: "custom", path: ["rules", i, "rule_id"], message: `rule_id ${r.rule_id} 重複` });
      seen.add(r.rule_id);
    });
  });

/**
 * 這一下模型的摘要。reason（judgeable 是 false 時才有）：not_visible、timeout、provider_error、bad_response、
 * view_not_supported（這個角度沒有題目可問）、judge_error（MCP 工具出錯，看後端紀錄）、
 * no_peak（只有 phase final 會有：找不到同一下 peak 的結果，沒送、過期或被擠掉）。
 * phase final 等 peak 等超過 GC_LIVE_JUDGE_TIMEOUT_S 也是 timeout。
 */
export const LiveRepModel = z
  .strictObject({
    /** 實際回答的模型（例 typesafe/jev-1.14-20261014）；沒問到是 null。 */
    model: Id.nullable(),
    judgeable: z.boolean(),
    reason: Id.nullable(),
    /** 模型呼叫本身幾毫秒（judge service 量的）；沒問到是 null。 */
    latency_ms: Ms.nullable(),
  })
  .refine((m) => m.judgeable === (m.reason === null), {
    path: ["reason"],
    message: "judgeable 是 false 時才有 reason，true 時填 null",
  });

/**
 * 後端量的時間（毫秒）：model_ms＝經 MCP 呼叫 judge 那一段，verifier_ms 同理，total_ms＝整個請求。
 * phase final 沒呼叫模型：model_ms＝這次請求等 peak 的時間（peak 早就問完或沒有 peak 是 0）；模型本身多久看 model.latency_ms。
 */
export const LiveRepTiming = z.strictObject({ model_ms: Ms, verifier_ms: Ms, total_ms: Ms });

/** `POST /api/live/reps` 的 200 回應（不給 phase、phase final）：報告 `reps[]` 的一項（rep、status、n_issues、checks）加上模型摘要和時間。 */
export const LiveRepResult = z
  .strictObject({
    /** 後端轉成小寫。 */
    set_key: SetKey.regex(UUID, { error: "回應的 set_key 是小寫" }),
    rep: RepNo,
    status: z.enum(["ok", "fix", "undecidable"]),
    n_issues: Count,
    /** 只列瀏覽器送了的規則（meta.rules），照規則檔的順序。 */
    checks: z.array(CheckRow).min(1, { error: "至少要有一列檢查" }),
    model: LiveRepModel,
    timing: LiveRepTiming,
    /** 規則一方是瀏覽器算的；報告用後端的規則，兩邊可能不一樣。 */
    rule_source: z.literal("browser"),
  })
  .superRefine((r, ctx) => {
    const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path, message });
    const fixes = r.checks.filter((c) => c.outcome === "fix").length;
    if (r.n_issues !== fixes) issue(["n_issues"], `n_issues 是 ${r.n_issues}，outcome＝fix 的有 ${fixes} 列`);
    if ((r.status === "fix") !== fixes > 0) issue(["status"], "有 outcome＝fix 的列時 status 是 fix，沒有就不能是 fix");
    r.checks.forEach((c, i) => {
      if (c.rep !== r.rep) issue(["checks", i, "rep"], `這一列是第 ${c.rep} 下，回應是第 ${r.rep} 下`);
    });
  });

/**
 * phase peak 的 200 回應（ROY-796）：只有模型摘要，沒有 checks（要等 final 帶最終規則才查核）。
 * 模型失敗也回 200（同 LiveRepResult 的 model）。前端可以先拿它顯示，但定案看 final 的 LiveRepResult。
 */
export const LiveRepPeak = z.strictObject({
  set_key: SetKey.regex(UUID, { error: "回應的 set_key 是小寫" }),
  rep: RepNo,
  phase: z.literal("peak"),
  model: LiveRepModel,
  /** model_ms＝經 MCP 呼叫 judge 那一段，total_ms＝整個請求（含驗圖、存圖）。 */
  timing: z.strictObject({ model_ms: Ms, total_ms: Ms }),
});

export const schemas = { LiveRepMeta, LiveRepResult, LiveRepPeak };

/** 匯出檔頂層 $ref 到 LiveRepResult：後端可以直接用整個檔驗回應。peak 的回應用 $defs 的 LiveRepPeak。 */
export const contractNames = { live_rep: "LiveRepResult" };

export const fixtures: FixtureManifest = {
  "meta_bicep_curl.json": "LiveRepMeta",
  "meta_peak.json": "LiveRepMeta",
  "meta_final.json": "LiveRepMeta",
  "result_jev.json": "LiveRepResult",
  "result_model_timeout.json": "LiveRepResult",
  "result_final_no_peak.json": "LiveRepResult",
  "peak_jev.json": "LiveRepPeak",
  "invalid/meta_repeated_rule.json": { schema: "LiveRepMeta", expect: "rule_id upper_arm_swing 重複" },
  "invalid/meta_final_without_rules.json": { schema: "LiveRepMeta", expect: "phase 是 final 時要有 rules" },
  "invalid/meta_phase_unknown.json": { schema: "LiveRepMeta", expect: "$.phase" },
  "invalid/peak_with_checks.json": { schema: "LiveRepPeak", expect: "checks" },
  "invalid/result_n_issues_wrong.json": { schema: "LiveRepResult", expect: "outcome＝fix 的有 1 列" },
  "invalid/result_reason_when_judgeable.json": {
    schema: "LiveRepResult",
    expect: "judgeable 是 false 時才有 reason",
  },
};
