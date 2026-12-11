/**
 * 動作目錄（Catalog）：GET /api/exercises。選動作、看要領、常見錯誤、手機怎麼擺都從這裡來。
 * 由 D5c 實作：清單用 D2c 的 list_exercises()；沒有 catalog.json 的動作回 coming_soon（內容欄填 null 或空陣列）。
 * 鏡頭距離不用公尺表達，改用「哪些部位要入鏡」（must_include）。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, Count, Id, LocalizedText, Slug } from "./common.ts";
import { CameraView } from "./standards.ts";

/** 要入鏡的部位；和 session 取景檢查（framing.parts）的鍵一樣。 */
export const BodyPart = z.enum(["head", "hips", "feet"]);

export const Camera = z.strictObject({
  views: z.array(CameraView).min(1),
  must_include: z.array(BodyPart).min(1),
  tips: LocalizedText,
});

export const CommonError = z.strictObject({ rule_id: Slug, label: LocalizedText });

export const RestByLevel = z.strictObject({ beginner: Count, intermediate: Count, advanced: Count });

export const Exercise = z
  .strictObject({
    id: Slug,
    name: LocalizedText,
    status: z.enum(["available", "coming_soon"]),
    camera: Camera.nullable(),
    cues: z.array(LocalizedText),
    common_errors: z.array(CommonError),
    /** 每組之間休息幾秒（依程度）。 */
    rest_sec_by_level: RestByLevel.nullable(),
    /** Q 版人偶的示範動作 id（D9）；還沒有填 null。 */
    motion_id: Id.nullable(),
  })
  .superRefine((e, ctx) => {
    if (e.status !== "available") return;
    for (const k of ["camera", "rest_sec_by_level"] as const)
      if (e[k] === null) ctx.addIssue({ code: "custom", path: [k], message: `available 的動作要有 ${k}` });
  });

export const Catalog = z.strictObject({ exercises: z.array(Exercise) }).superRefine((c, ctx) => {
  const seen = new Set<string>();
  c.exercises.forEach((e, i) => {
    if (seen.has(e.id)) ctx.addIssue({ code: "custom", path: ["exercises", i, "id"], message: `動作 ${e.id} 重複` });
    seen.add(e.id);
  });
});

export const schemas = { Catalog };

export const contractNames = { catalog: "Catalog" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/exercises",
    status: 200,
    response: "Catalog",
    fixtures: ["exercises.json", "one_exercise.json"],
  },
];

export const fixtures: FixtureManifest = {
  "exercises.json": "Catalog",
  "one_exercise.json": "Catalog",
};
