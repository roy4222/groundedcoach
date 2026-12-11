/**
 * 題庫（Questions）：MCP Resource `gc://standards/questions/{exercise}` 的內容，給決策模型（judge）問。
 * 沒有 HTTP 端點。格式正本在 ROY-605（docs/standards/README.md 的 questions.json、models.py 的 questions_doc）；
 * 題型與 criteria 照 OpenRouter Decisions API（noul／choice／score）。題目內容歸 ROY-608、D12a–d。
 * 這裡比 ROY-605 多一條：選擇題一定要有「看不出來」選項（cannot_tell），不能逼模型硬猜。
 */
import { z } from "zod";
import { type FixtureManifest, Id, Slug, Str } from "./common.ts";
import { CameraView, Source } from "./standards.ts";

/** 選擇題一定要有的「看不出來」選項代號。 */
export const CANNOT_TELL = "cannot_tell";

const NonEmpty = Str.min(1, { error: "不能是空字串" });

const base = {
  question_id: Slug,
  instructions: NonEmpty,
  /** 對到同一個動作的規則 id；拍攝提醒這類不是規則的題目填 null。 */
  maps_to_rule: Slug.nullable(),
  source: Source,
  applicable_views: z.array(CameraView).min(1),
};

/** 是非題：criteria 是 null，或只有 true、false 兩個鍵。 */
const Noul = z.strictObject({
  ...base,
  type: z.literal("noul"),
  criteria: z.strictObject({ true: NonEmpty, false: NonEmpty }).nullable(),
});

/** 單選題：鍵是選項代號、值是說明或 null；至少 2 個選項，其中一個是 cannot_tell。 */
const Choice = z
  .strictObject({
    ...base,
    type: z.literal("choice"),
    criteria: z.record(Slug, NonEmpty.nullable()),
  })
  .superRefine((q, ctx) => {
    const keys = Object.keys(q.criteria);
    if (keys.length < 2) ctx.addIssue({ code: "custom", path: ["criteria"], message: "選擇題至少要有 2 個選項" });
    if (!keys.includes(CANNOT_TELL))
      ctx.addIssue({ code: "custom", path: ["criteria"], message: `選擇題要有「看不出來」選項 ${CANNOT_TELL}` });
  });

/** 等級題：由低到高的等級清單，至少 2 級。 */
const Score = z.strictObject({ ...base, type: z.literal("score"), criteria: z.array(NonEmpty).min(2) });

export const Question = z.discriminatedUnion("type", [Noul, Choice, Score]);

export const Questions = z
  .strictObject({
    exercise: Slug,
    /** 沒有 questions.json 時是 null，questions 是空陣列。 */
    questions_version: Id.nullable(),
    questions: z.array(Question),
  })
  .superRefine((d, ctx) => {
    const seen = new Set<string>();
    d.questions.forEach((q, i) => {
      if (seen.has(q.question_id))
        ctx.addIssue({ code: "custom", path: ["questions", i, "question_id"], message: `題號 ${q.question_id} 重複` });
      seen.add(q.question_id);
    });
    if (d.questions_version === null && d.questions.length > 0)
      ctx.addIssue({ code: "custom", path: ["questions_version"], message: "有題目時要有 questions_version" });
  });

export const schemas = { Questions };

export const contractNames = { questions: "Questions" };

export const fixtures: FixtureManifest = {
  "bicep_curl.json": "Questions",
  "invalid/choice_without_cannot_tell.json": {
    schema: "Questions",
    expect: "$.questions[1].criteria: 選擇題要有「看不出來」選項 cannot_tell",
  },
};
