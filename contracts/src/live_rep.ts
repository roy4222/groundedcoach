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
  /** 每個示範碼（沒帶碼時每個來源位址）每分鐘幾下（GC_RATE_LIVE_REPS_PER_MIN）。 */
  per_min: 40,
  /** 同一個 set_key 最多幾個請求（GC_LIVE_JUDGE_MAX_REPS）；算請求次數，同一下重送也算一次。 */
  per_set: 30,
  /** 整個後端同時在問的下數（GC_LIVE_JUDGE_CONCURRENCY），滿了回 503，不排隊。 */
  concurrency: 4,
} as const;

/** 這個端點會回的錯誤（狀態碼 → 代碼）。三個上限在驗圖之前先查（滿了不解碼）。每分鐘、每組、同時三個上限在 GC_API_OPEN=1、GC_API_NO_CODE=1 時照樣有效（擋費用）。 */
export const LIVE_REP_ERRORS = [
  { status: 400, code: "bad_request", when: "part 名不對、重複、少 meta 或 bottom；meta 格式不對" },
  { status: 401, code: "unauthorized", when: "守門要碼時（沒設 GC_API_OPEN、GC_API_NO_CODE）沒帶或帶錯示範碼" },
  { status: 404, code: "not_found", when: "GC_LIVE_JUDGE 沒開" },
  { status: 413, code: "too_large", when: "整個請求超過 max_bytes" },
  { status: 415, code: "unsupported_media_type", when: "不是 multipart/form-data" },
  { status: 422, code: "bad_image", when: "不是 JPEG／PNG、檔頭讀不出寬高、單張太大、任一邊不在 256–1568 px（解碼前先看檔頭）、解不開" },
  { status: 429, code: "rate_limited", when: "每分鐘超過 per_min；附 Retry-After" },
  { status: 429, code: "set_cap", when: "同一個 set_key 超過 per_set" },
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
    rules: z.array(LiveRepRule).min(1).max(LIVE_REP_LIMITS.max_rules),
  })
  .superRefine((m, ctx) => {
    const seen = new Set<string>();
    m.rules.forEach((r, i) => {
      if (seen.has(r.rule_id))
        ctx.addIssue({ code: "custom", path: ["rules", i, "rule_id"], message: `rule_id ${r.rule_id} 重複` });
      seen.add(r.rule_id);
    });
  });

/**
 * 這一下模型的摘要。reason（judgeable 是 false 時才有）：not_visible、timeout、provider_error、bad_response、
 * view_not_supported（這個角度沒有題目可問）、judge_error（MCP 工具出錯，看後端紀錄）。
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

/** 後端量的時間（毫秒）：model_ms＝經 MCP 呼叫 judge 那一段，verifier_ms 同理，total_ms＝整個請求。 */
export const LiveRepTiming = z.strictObject({ model_ms: Ms, verifier_ms: Ms, total_ms: Ms });

/** `POST /api/live/reps` 的 200 回應：報告 `reps[]` 的一項（rep、status、n_issues、checks）加上模型摘要和時間。 */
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

export const schemas = { LiveRepMeta, LiveRepResult };

/** 匯出檔頂層 $ref 到 LiveRepResult：後端可以直接用整個檔驗回應。 */
export const contractNames = { live_rep: "LiveRepResult" };

export const fixtures: FixtureManifest = {
  "meta_bicep_curl.json": "LiveRepMeta",
  "result_jev.json": "LiveRepResult",
  "result_model_timeout.json": "LiveRepResult",
  "invalid/meta_repeated_rule.json": { schema: "LiveRepMeta", expect: "rule_id upper_arm_swing 重複" },
  "invalid/result_n_issues_wrong.json": { schema: "LiveRepResult", expect: "outcome＝fix 的有 1 列" },
  "invalid/result_reason_when_judgeable.json": {
    schema: "LiveRepResult",
    expect: "judgeable 是 false 時才有 reason",
  },
};
