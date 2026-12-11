/**
 * 各概念共用的小型別。這個檔不匯出 `schemas`，所以 check／export 不把它當成一個概念。
 *
 * 共同慣例（期中 `groundedcoach/schema/__init__.py:1`）：不適用填 null、不省略 key；
 * 物件不允許多餘的鍵（strictObject → `additionalProperties: false`），
 * 「名稱→值」的表（metrics、set_metrics、angles、probabilities）除外。
 */
import { z } from "zod";

/** 合約版本。改欄位一律開「合約變更」票，並改這個值（歷次變更見 README「合約變更」）。 */
export const SCHEMA_VERSION = "1.1";
export const SchemaVersion = z.literal(SCHEMA_VERSION);

/** 無影像守門：照期中 `counting/session.py:82-99`。 */
export const MAX_STR_LEN = 2000;
const NO_IMAGE = /^(?!\/9j\/|iVBOR)(?![\s\S]*base64,)[\s\S]*$/;

/** 自由文字：超過 max 字、含 `base64,`、以 JPEG／PNG 的 base64 開頭就擋。 */
export const strMax = (max: number) =>
  z
    .string()
    .max(max, { error: `字串超過 ${max} 字（疑似影像資料）` })
    .regex(NO_IMAGE, { error: "不能放影像或 base64 資料" });
/** 合約裡的自由文字預設都用它（2000 字）。例外只有報告的 system1.text（8000 字）。 */
export const Str = strMax(MAX_STR_LEN);
export const Id = Str.min(1, { error: "不能是空字串" });

/** 相對路徑：不以 / \ ~ 開頭、不帶 scheme（file:、C: 都算）、不含 `..` 段（只存參照，不洩漏主機目錄）。 */
const REL_PATH = String.raw`(?![/\\~])(?![A-Za-z][A-Za-z0-9+.-]*:)(?![\s\S]*(?:^|[/\\])\.\.(?:[/\\]|$))`;
export const RelPath = Id.regex(new RegExp(`^${REL_PATH}`), {
  error: "要是相對路徑，不能以 / 或 ~ 開頭、不能帶 file: 之類的 scheme、不能含 ..",
});
/** 相對路徑或 http(s) URL（影片來源、影片網址用）。 */
export const RelPathOrUrl = Id.regex(new RegExp(`^(?:https?://|${REL_PATH})`), {
  error: "要是相對路徑或 http(s) URL，不能是絕對路徑或 file: URL",
});

/** ISO 8601 時間，要帶時區（Z 或 +08:00）。 */
export const DateTime = z.iso.datetime({ offset: true, error: "要是帶時區的 ISO 8601 時間" });
/** 日期 YYYY-MM-DD（訓練日、週一、出處讀取日）。 */
export const IsoDate = z.iso.date({ error: "要是 YYYY-MM-DD 日期" });

/** 小寫英文開頭、小寫英數與底線：動作 id、規則 id、題號（ROY-605 `validate.py` 的 ID_RE）。 */
export const Slug = Str.regex(/^[a-z][a-z0-9_]*$/, { error: "要是小寫英數與底線、英文開頭" });
/** http(s) 網址（出處）。 */
export const HttpUrl = Str.regex(/^https?:\/\/[^\s/]+\.[^\s]+$/, { error: "要是 http(s) 網址" });

export const Lang = z.enum(["en", "zh"]);
export const LocalizedText = z.strictObject({ en: Str, zh: Str });

/** 指標單位。沒有長度單位（公尺、公分、毫米）：單一鏡頭量不準。 */
export const Unit = z.enum([
  "deg",
  "sec",
  "deg_per_sec",
  "pct",
  "pct_of_first_rep",
  "torso_len",
  "count",
  "ratio",
]);

export const Seconds = z.number().min(0);
export const Ratio01 = z.number().min(0).max(1);
export const Count = z.int().min(0);
export const RepNo = z.int().min(1);
export const Ms = z.number().min(0);

/** 期中 `schema/pose.py:19-20` 的視角與左右。 */
export const View = z.enum(["front", "side", "34", "unknown"]);
export const Side = z.enum(["left", "right", "both"]);

/** MoveNet 17 點，COCO 順序（期中 `schema/pose.py:11-16`）。 */
export const KEYPOINT_NAMES = [
  "nose", "left_eye", "right_eye", "left_ear", "right_ear",
  "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
  "left_wrist", "right_wrist", "left_hip", "right_hip",
  "left_knee", "right_knee", "left_ankle", "right_ankle",
] as const;
export const KeypointName = z.enum(KEYPOINT_NAMES);

/** 規則的比較方式（期中 `counting/rep_table.py:15`）。 */
export const Op = z.enum([">", "<", ">=", "<="]);
/** 門檻值的來源：文獻、提案、校正過（期中 `schema/exercise.py:38` 的 VALUE_STATUS）。 */
export const ValueStatus = z.enum(["source", "proposed", "calibrated"]);

/** 錯誤格式：`{error:{code,message}}`。 */
export const ErrorBody = z.strictObject({ code: Id, message: Str });
export const ErrorResponse = z.strictObject({ error: ErrorBody });

/** 「名稱→數字或 null」的表（允許任意鍵）。 */
export const NumTable = z.record(Id, z.number().nullable());

export type Endpoint = {
  method: "GET" | "POST" | "PUT";
  path: string;
  /** 成功時的 HTTP 狀態碼。 */
  status: number;
  /** 回應 body 用哪個 schema；回二進位（圖、影片）時是 null。 */
  response: string | null;
  /** 這個端點的範例檔（相對 `fixtures/<概念>/`）。 */
  fixtures: string[];
  /** 請求 body：JSON 填 schema 名（同一個概念的 schemas 裡）；上傳檔案填 "multipart"；沒有 body 不填。 */
  request?: string;
  /** 回二進位時的 Content-Type（例 "image/*"、"video/*"）；api:check 照它驗。 */
  content_type?: string;
  /** 選配端點：後端可以不做（回 404），api:check 記 SKIP 不算失敗。 */
  optional?: boolean;
  note?: string;
};

/**
 * 範例檔清單（相對 `fixtures/<概念>/`）：
 * - 合法範例：值是 schema 名。
 * - 壞檔（放 `invalid/`）：`{schema, expect}`；`expect` 是擋下原因裡一定要出現的字，
 *   防止壞檔因為別的原因被擋而誤以為規則有效。
 */
export type FixtureManifest = Record<string, string | { schema: string; expect: string }>;
