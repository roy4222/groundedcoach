/**
 * 動作標準（規則）：GET /api/exercises/{exercise}/standards 回的形狀，等於 MCP Resource
 * `gc://standards/rules/{exercise}` 的內容。檔案格式（rules.json）與這個輸出的正本在 ROY-605
 * （docs/standards/README.md、src/groundedcoach/standards/models.py 的 rules_doc）；兩邊對不上以 ROY-605 為準，修這裡。
 * 規則的內容與門檻不歸這裡管（ROY-605、ROY-608、D12a–d）。
 */
import { z } from "zod";
import {
  type Endpoint,
  type FixtureManifest,
  HttpUrl,
  Id,
  IsoDate,
  KEYPOINT_NAMES,
  LocalizedText,
  Op,
  Slug,
  Str,
  ValueStatus,
  View,
} from "./common.ts";

type ExtraJson = string | number | boolean | null | ExtraJson[] | { [k: string]: ExtraJson };
/** extra 的值：任意 JSON，但每個字串都過 Str 的守門（不能放影像、base64、超過 2000 字），數字要有限。 */
const ExtraValue: z.ZodType<ExtraJson> = z.lazy(() =>
  z.union([Str, z.number(), z.boolean(), z.null(), z.array(ExtraValue), z.record(Id, ExtraValue)]),
);

/** 出處：網址＋讀取日期。rules.json 裡是 source（網址字串）＋source_read_at，經 MCP 輸出合成這個物件。 */
export const Source = z.strictObject({ url: HttpUrl, read_at: IsoDate });

/** 拍攝角度（不含 unknown）。 */
export const CameraView = View.exclude(["unknown"]);

/** 關節名：MoveNet 17 點去掉左右（ROY-605 `validate.py` 的 JOINTS）。 */
export const JOINTS = [...new Set(KEYPOINT_NAMES.map((n) => n.replace(/^(left|right)_/, "")))] as [string, ...string[]];
export const Joint = z.enum(JOINTS);

/** 一條規則。rules.json 的 `id` 在這裡叫 `rule_id`，`required_view` 併進 `applicable_views`。 */
export const Rule = z.strictObject({
  rule_id: Slug,
  feature: Slug,
  op: Op,
  value: z.number(),
  value_status: ValueStatus,
  source: Source,
  applicable_views: z.array(CameraView).min(1),
  required_joints: z.array(Joint).min(1),
  message: LocalizedText,
  /** rules.json 裡其他欄位原樣放這裡，例 trunk_swing 的 `or`、hip_rise_first 的 `min_duration_sec`。 */
  extra: z.record(Id, ExtraValue),
});

export const Standards = z
  .strictObject({
    exercise: Slug,
    rules_version: Id,
    rules: z.array(Rule),
    /** 單一鏡頭看不到、不判斷的項目。 */
    unobservable: z.array(Slug),
  })
  .superRefine((d, ctx) => {
    const seen = new Set<string>();
    d.rules.forEach((r, i) => {
      if (seen.has(r.rule_id))
        ctx.addIssue({ code: "custom", path: ["rules", i, "rule_id"], message: `規則 ${r.rule_id} 重複` });
      seen.add(r.rule_id);
    });
  });

export const schemas = { Standards };

export const contractNames = { standards: "Standards" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/exercises/{exercise}/standards",
    status: 200,
    response: "Standards",
    fixtures: ["bicep_curl.json"],
    note: "等於 MCP gc://standards/rules/{exercise}；沒有這個動作回 404 not_found",
  },
];

export const fixtures: FixtureManifest = {
  "bicep_curl.json": "Standards",
  "invalid/rule_without_source_url.json": { schema: "Standards", expect: "$.rules[1].source.url: 缺少必填鍵" },
};

/** 給測試與文件用：rules.json 的期中 9 欄 → 這裡的鍵（`schema/exercise.py` 的 FORM_CHECK_FIELDS）。 */
export const MIDTERM_RULE_FIELD_MAP: Record<string, string> = {
  id: "rule_id",
  feature: "feature",
  op: "op",
  value: "value",
  message: "message",
  required_joints: "required_joints",
  required_view: "applicable_views",
  source: "source",
  value_status: "value_status",
};
