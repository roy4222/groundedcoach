/**
 * Form Judge（決策模型）對一下、一題的結果。欄位名照 ROY-606（used_frames、judgeable）。
 * 機率是「模型回傳的選項機率」，不是校準過的機率；0.7／0.3 是提案門檻、未校正。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Id, Ms, Ratio01, RepNo } from "./common.ts";

/** 機率四捨五入到小數兩位，加總容許 ±0.02。 */
export const PROB_SUM_TOLERANCE = 0.02;

/**
 * 選項→機率。noul（是非題）的鍵是 "true"、"false"；choice 的鍵是選項名；score 的鍵是等級編號字串（"0"、"1"…）。
 */
export const Probabilities = z
  .record(Id, Ratio01)
  .refine((p) => Object.keys(p).length >= 2, { message: "至少要有兩個選項" })
  .refine((p) => Math.abs(Object.values(p).reduce((a, b) => a + b, 0) - 1) <= PROB_SUM_TOLERANCE, {
    message: `機率加總要是 1（容許 ±${PROB_SUM_TOLERANCE}）`,
  });

/** 選到的答案：noul、choice 是選項字串，score 是數字（例 1.99）。 */
export const Choice = z.union([Id, z.number()]);

export const QuestionType = z.enum(["noul", "choice", "score"]);

/** ≥0.7 算 yes、≤0.3 算 no、中間 uncertain；看不到（不可判）是 not_visible。 */
export const JudgeVerdict = z.enum(["yes", "no", "uncertain", "not_visible"]);

type Issue = (path: (string | number)[], message: string) => void;

/**
 * 模型答案內部要一致；JudgeResult、檢查清單的 model、句子的 basis.model 共用。
 * choice 是字串時要是 probabilities 的一個選項；有 verdict 和 judgeable 時，不可判 ⇔ not_visible。
 */
export function checkModelAnswer(
  m: { choice: string | number | null; probabilities: Record<string, number> | null; verdict?: string | null; judgeable?: boolean },
  issue: Issue,
) {
  if (typeof m.choice === "string" && m.probabilities && !Object.hasOwn(m.probabilities, m.choice))
    issue(["choice"], `choice ${m.choice} 不在 probabilities 的選項裡`);
  if (m.verdict != null && m.judgeable !== undefined && (m.verdict === "not_visible") === m.judgeable)
    issue(["verdict"], "judgeable 是 false 時 verdict 是 not_visible，反過來也一樣");
}

export const JudgeResult = z
  .strictObject({
    rep: RepNo,
    question_id: Id,
    type: QuestionType,
    choice: Choice.nullable(),
    probabilities: Probabilities.nullable(),
    /** 有的模型 score 題回 0，所以可以是 null；裁定不用這個欄位。 */
    confidence: Ratio01.nullable(),
    verdict: JudgeVerdict.nullable(),
    /** 用了哪幾張關鍵幀：session 的 keyframes[].id。 */
    used_frames: z.array(Id),
    latency_ms: Ms,
    judgeable: z.boolean(),
    status: z.enum(["ok", "timeout", "unavailable"]),
    cost_usd: z.number().min(0).nullable(),
  })
  .superRefine((j, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    const ok = j.status === "ok";
    for (const k of ["choice", "probabilities", "verdict"] as const)
      if (ok !== (j[k] !== null)) issue(k, `status 是 ok 才有 ${k}，timeout／unavailable 時填 null`);
    if (!ok && j.judgeable) issue("judgeable", "status 不是 ok 時 judgeable 要是 false");
    if (!ok) return;
    checkModelAnswer(j, (p, m) => issue(String(p[0]), m));
    const keys = Object.keys(j.probabilities ?? {}).sort();
    if (j.type === "score") {
      if (typeof j.choice !== "number") issue("choice", "score 題的 choice 是數字");
      if (!keys.every((k) => /^\d+$/.test(k))) issue("probabilities", "score 題的選項是等級編號（\"0\"、\"1\"…）");
    } else if (typeof j.choice !== "string") issue("choice", `${j.type} 題的 choice 是選項字串`);
    if (j.type === "noul") {
      if (keys.join() !== "false,true") issue("probabilities", "noul 題的選項剛好是 \"true\"、\"false\"");
      const p = j.probabilities?.true;
      if (p !== undefined && ((j.verdict === "yes" && p <= 0.5) || (j.verdict === "no" && p >= 0.5)))
        issue("verdict", `verdict 是 ${j.verdict}，"true" 的機率卻是 ${p}`);
    }
  });

/** 匯出檔 schema/judge_result.schema.json、範例 fixtures/judge_result/。 */
export const concept = "judge_result";
export const schemas = { JudgeResult };
export const contractNames = { judge_result: "JudgeResult" };
/** Form Judge 是 MCP 工具，不是 HTTP 端點；結果併進報告的檢查清單。 */
export const endpoints: Endpoint[] = [];

export const fixtures: FixtureManifest = {
  "noul_ok.json": "JudgeResult",
  "choice_ok.json": "JudgeResult",
  "score_null_confidence.json": "JudgeResult",
  "not_visible.json": "JudgeResult",
  "timeout.json": "JudgeResult",
  "invalid/probabilities_sum_not_one.json": { schema: "JudgeResult", expect: "$.probabilities: 機率加總要是 1" },
  "invalid/timeout_with_probabilities.json": { schema: "JudgeResult", expect: "status 是 ok 才有 probabilities" },
  "invalid/score_choice_string.json": { schema: "JudgeResult", expect: "score 題的 choice 是數字" },
  "invalid/noul_wrong_keys.json": { schema: "JudgeResult", expect: "noul 題的選項剛好是" },
  "invalid/noul_verdict_against_probability.json": { schema: "JudgeResult", expect: "verdict 是 yes，\"true\" 的機率卻是 0.05" },
};
