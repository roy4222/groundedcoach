/**
 * 一個工作的完整流程紀錄（McpCalls，ROY-787）：GET /api/jobs/{job_id}/mcp/calls。Agent 流程紀錄頁（/agent-log/:jobId）用。
 * 後端讀 runs/ 底下的稽核檔 mcp_audit.jsonl、決策模型紀錄 judge_calls.jsonl、語言模型紀錄 llm_calls.jsonl，
 * 加上這個工作的進度事件與報告，依時間排好。不給 user_id、提示詞、模型回的原文；MCP 呼叫的參數只給鍵名。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Count, DateTime, Id, Ms, RepNo, Slug, Str } from "./common.ts";

/** 稽核檔的一列（經主 MCP server 的一次 tool／resource／prompt 呼叫）。 */
export const McpCall = z.strictObject({
  /** 這個工作的第幾列（照稽核檔的順序，也就是結束的先後），從 1 開始、連續。 */
  seq: z.int().min(1),
  /** 呼叫結束的時間（稽核檔只到秒）。 */
  ts: DateTime,
  /** 呼叫開始距工作開始幾毫秒；對得到進度事件時用事件的毫秒時間算，對不到時用稽核的秒數。算不出來是 null。 */
  t_ms: Ms.nullable(),
  kind: z.enum(["tool", "resource", "prompt"]),
  /** tool 或 prompt 的名字；resource 是 URI。 */
  name: Id,
  /** 對不到掛載的記 unknown。 */
  namespace: Slug,
  ok: z.boolean(),
  /** MCP server 記下的耗時。 */
  ms: Ms,
  /** 參數只給鍵名，不給值（值可能有 user_id、整份報告）。 */
  arg_keys: z.array(Id),
  /** 參數裡的第幾下（只有帶 rep 的工具有，例 judge_ask_rep）；用來對到同一下的決策模型呼叫。 */
  rep: RepNo.nullable(),
  /** 哪一站呼叫的（進度事件的 step_id，例 judge、coach）；對不到進度事件是 null。 */
  step_id: Slug.nullable(),
});

/** 決策模型對一題的回答。題庫裡的每一題都有一筆，沒問的也有；這一下實際問了哪些看 JudgeCall.question_ids。 */
export const JudgeAnswer = z.strictObject({
  question_id: Id,
  /** 選了哪個選項；這題沒問（例：要正面視角）、或問了沒拿到回答是 null。 */
  choice: Id.nullable(),
  /** 選到的選項的機率；沒問、或問了沒拿到是 null。 */
  probability: z.number().min(0).max(1).nullable(),
  judgeable: z.boolean(),
});

/** judge_calls.jsonl 的一列：Judge agent 為某一下問一次決策模型。 */
export const JudgeCall = z.strictObject({
  ts: DateTime,
  rep: RepNo,
  /** 實際回答的模型；沒拿到回應（逾時、出錯、這個視角不問）是 null，這時 outcome 不是 ok（ROY-795）。 */
  model: Id.nullable(),
  latency_ms: Ms.nullable(),
  cost_usd: z.number().min(0).nullable(),
  /** ok；其他值（逾時、失敗、改用規則判斷）照紀錄原樣。 */
  outcome: Id,
  /** 失敗時的例外類別名，成功是 null。 */
  error_type: Id.nullable(),
  answers: z.array(JudgeAnswer),
  /**
   * 這一下實際問模型的題（judge_calls.jsonl 的 question_ids，ROY-798）：這個視角不問的題不在裡面，
   * 整下都不問（outcome 是 view_not_supported）是空陣列。逾時那一下也照這個分得出哪些題有問、哪些本來就不問。
   * 舊紀錄沒有這欄時不給（不是 null）：畫面照 outcome 推（逾時、出錯當題都問了）。
   */
  question_ids: z.array(Id).optional(),
});

/** llm_calls.jsonl 的一列：Coach agent（或改寫句子時）呼叫一次語言模型。不含提示詞與回的原文。 */
export const LlmCall = z.strictObject({
  ts: DateTime,
  /** 誰呼叫的（coach、verifier…），紀錄沒寫是 null。 */
  role: Slug.nullable(),
  model: Id,
  latency_ms: Ms.nullable(),
  prompt_tokens: Count.nullable(),
  completion_tokens: Count.nullable(),
  cost_usd: z.number().min(0).nullable(),
  finish_reason: Id.nullable(),
  schema_ok: z.boolean().nullable(),
  /** 這次呼叫沒有錯誤。 */
  ok: z.boolean(),
  /** 備援：原本要用、失敗後換掉的模型；沒換是 null。 */
  fallback_from: Id.nullable(),
});

/** Verifier 查一句的結果（句子取自報告的 claims 與 removed）。 */
export const VerifiedSentence = z.strictObject({
  id: Id,
  text: Str,
  status: z.enum(["verified", "rewritten", "undecidable"]),
  /** 哪一種查核（all、cross_model…）。 */
  check: Id.nullable(),
  reason_code: Id.nullable(),
  rule_id: Id.nullable(),
  /** 擋下（移到報告的 removed）＝true；放行＝false。 */
  blocked: z.boolean(),
});

/** 擋下的原因與句數。 */
export const BlockReason = z.strictObject({ reason_code: Id, count: z.int().min(1) });

export const VerifierSummary = z
  .strictObject({
    /** 經 MCP 的查核次數（稽核裡 namespace＝verifier 的列數）。ROY-788 合併前是 0：查核在程式裡直接呼叫。 */
    mcp_calls: Count,
    /** 查核這一站花多久；進度事件沒有這站是 null。 */
    ms: Ms.nullable(),
    passed: Count,
    blocked: Count,
    reasons: z.array(BlockReason),
    sentences: z.array(VerifiedSentence),
  })
  .superRefine((v, ctx) => {
    const blocked = v.sentences.filter((s) => s.blocked).length;
    if (v.blocked !== blocked) ctx.addIssue({ code: "custom", path: ["blocked"], message: "blocked 要等於擋下的句數" });
    if (v.passed !== v.sentences.length - blocked)
      ctx.addIssue({ code: "custom", path: ["passed"], message: "passed 要等於放行的句數" });
    if (v.reasons.reduce((n, r) => n + r.count, 0) > v.blocked)
      ctx.addIssue({ code: "custom", path: ["reasons"], message: "原因的句數加起來不能大於 blocked" });
  });

/** 分析流程的一站（取自進度）：給流程圖的耗時用。 */
export const FlowStage = z.strictObject({ id: Slug, state: Id, ms: Ms.nullable() });

/**
 * calls 照稽核檔順序；judge、llm 照各自紀錄檔順序。namespaces 是主 MCP server 掛的全部 namespace（照分析流程排）。
 * verifier：沒有報告時 null。
 * job_id 是保留字 other（ROY-789）：不屬於任何工作的呼叫（稽核 job_id 是 null，例：存 Profile 的 profile_save），
 * 最近 50 列、最新的在前（seq 1 是最新的）；t_ms、started_at 是 null（沒有工作可以當起點）。範例 other.json。
 */
export const McpCalls = z
  .strictObject({
    job_id: Id,
    session_id: Id,
    exercise: Slug.nullable(),
    /** 工作開始的時間（t_ms 從這裡算）；算不出來是 null。 */
    started_at: DateTime.nullable(),
    total_ms: Ms.nullable(),
    reps_counted: Count.nullable(),
    namespaces: z.array(Slug).min(1),
    stages: z.array(FlowStage),
    calls: z.array(McpCall),
    judge: z.array(JudgeCall),
    llm: z.array(LlmCall),
    verifier: VerifierSummary.nullable(),
  })
  .superRefine((m, ctx) => {
    m.calls.forEach((c, i) => {
      if (c.seq !== i + 1) ctx.addIssue({ code: "custom", path: ["calls", i, "seq"], message: "seq 要從 1 開始連續" });
    });
    if (m.verifier) {
      const n = m.calls.filter((c) => c.namespace === "verifier").length;
      if (m.verifier.mcp_calls !== n)
        ctx.addIssue({ code: "custom", path: ["verifier", "mcp_calls"], message: "verifier.mcp_calls 要等於 namespace 是 verifier 的列數" });
    }
  });

export const schemas = { McpCalls };

export const contractNames = { mcp_calls: "McpCalls" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/jobs/{job_id}/mcp/calls",
    status: 200,
    response: "McpCalls",
    fixtures: ["done.json", "other.json", "live_timeout.json"],
    note: "這個工作的完整流程紀錄：每次 MCP 呼叫、決策模型、語言模型、查核結果；沒有這個工作回 404 not_found。job_id 是 other：不屬於任何工作的呼叫（最近 50 列、最新的在前；沒有也回 200、calls 空陣列）",
  },
];

export const fixtures: FixtureManifest = {
  "done.json": "McpCalls",
  "other.json": "McpCalls",
  /** 即時那組第 2 下模型逾時：judge 那一列 model 是 null、outcome 是 timeout（ROY-795）。
   * 每一下都帶 question_ids：這個視角只問 upper_arm_swing、torso_swing，elbow_flare 沒問（ROY-798）。 */
  "live_timeout.json": "McpCalls",
  "invalid/seq_gap.json": { schema: "McpCalls", expect: "seq 要從 1 開始連續" },
  "invalid/verifier_count.json": { schema: "McpCalls", expect: "verifier.mcp_calls 要等於 namespace 是 verifier 的列數" },
};
