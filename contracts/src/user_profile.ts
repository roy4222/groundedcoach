/**
 * 使用者背景（UserProfile）。不做登入：user_id 是瀏覽器第一次使用時用 crypto.randomUUID() 產生的隨機碼，
 * 另有 3 位示範使用者可切換。身高體重是使用者自己填的，不是量測值。
 * 端點由 D5a 實作；MCP 的 profile_get／profile_save 回這個格式（contracts/mcp/profile.json）。
 */
import { z } from "zod";
import { type Endpoint, type FixtureManifest, DateTime, Lang, Str } from "./common.ts";

/** 小寫英文、數字、底線、連字號，3–64 字；不能有斜線或點（後端拿它當資料夾名）。API 與 MCP 都用這個格式。 */
export const USER_ID_PATTERN = "^[a-z0-9_-]{3,64}$";
export const UserId = Str.regex(new RegExp(USER_ID_PATTERN), {
  error: "user_id 只能有小寫英文、數字、底線、連字號，3–64 字（不能有斜線或點）",
});

/** 3 位示範使用者：新手、有肩傷的中階、老手。 */
export const DEMO_USERS = ["demo_novice", "demo_injured", "demo_advanced"] as const;

export const Level = z.enum(["beginner", "intermediate", "advanced"]);

/** 傷病部位（使用者自填）。 */
export const InjuryArea = z.enum(["neck", "shoulder", "elbow", "wrist", "lower_back", "hip", "knee", "ankle"]);
export const Injury = z.strictObject({ area: InjuryArea, note: Str.nullable() });

/** 使用者自己填的欄位；PUT 的 body 就是這幾個鍵。 */
const editable = {
  nickname: Str.max(40).nullable(),
  level: Level,
  /** 每週運動幾次。 */
  weekly_frequency: z.int().min(0).max(14).nullable(),
  sex: z.enum(["female", "male", "other"]).nullable(),
  /** 自填；至少 50 公分（PM 12/11）。 */
  height_cm: z.number().min(50, { error: "height_cm 至少 50（公分）" }).max(250).nullable(),
  /** 自填；要大於 0（PM 12/11）。 */
  weight_kg: z.number().gt(0, { error: "weight_kg 要大於 0" }).max(300).nullable(),
  injuries: z.array(Injury),
  lang: Lang,
};

/** PUT /api/users/{user_id}/profile 的 body。user_id 取路徑；updated_at、is_demo、is_default 由後端填。 */
export const ProfileUpdate = z.strictObject(editable);

export const UserProfile = z
  .strictObject({
    user_id: UserId,
    ...editable,
    /** 還沒存過（is_default）時是 null。 */
    updated_at: DateTime.nullable(),
    is_demo: z.boolean(),
    /** 這位使用者還沒填背景，回的是預設值：新手、無傷病（D5a 驗收第 11 條用）。 */
    is_default: z.boolean(),
  })
  .superRefine((p, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    if (p.is_demo !== (DEMO_USERS as readonly string[]).includes(p.user_id))
      issue("is_demo", `is_demo 只給 ${DEMO_USERS.join("、")}`);
    if (p.is_default) {
      if (p.level !== "beginner") issue("level", "is_default 時是預設值：level 要是 beginner");
      if (p.injuries.length > 0) issue("injuries", "is_default 時是預設值：injuries 要是空陣列");
      if (p.updated_at !== null) issue("updated_at", "is_default 時還沒存過：updated_at 填 null");
    } else if (p.updated_at === null) issue("updated_at", "存過的背景要有 updated_at");
  });

export const schemas = { UserProfile, ProfileUpdate };

export const contractNames = { user_profile: "UserProfile" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/users/{user_id}/profile",
    status: 200,
    response: "UserProfile",
    fixtures: ["demo_novice.json", "demo_injured.json", "demo_advanced.json", "default.json"],
    note: "沒填過背景的使用者回預設值（is_default: true），不回 404",
  },
  {
    method: "PUT",
    path: "/api/users/{user_id}/profile",
    status: 200,
    response: "UserProfile",
    fixtures: [],
    request: "ProfileUpdate",
    note: "body 是 ProfileUpdate；回存好的整份背景",
  },
];

export const fixtures: FixtureManifest = {
  "default.json": "UserProfile",
  "demo_novice.json": "UserProfile",
  "demo_injured.json": "UserProfile",
  "demo_advanced.json": "UserProfile",
  "update_example.json": "ProfileUpdate",
  "invalid/level_expert.json": { schema: "UserProfile", expect: "$.level: Invalid option" },
  "invalid/user_id_with_slash.json": { schema: "UserProfile", expect: "$.user_id: user_id 只能有小寫英文" },
};
