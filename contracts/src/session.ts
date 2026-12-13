/**
 * 一組訓練（session）：期中 10 鍵＋期末新鍵；每一下（RepRow）：期中 18 欄＋metrics、rule_checks，
 * 後面可以再接規則條件用到的特徵值（頂層，數字或 null；PM 12/11，見 RepRow）。
 * 期中欄位只增不改（`schema/rep.py`、`schema/session.py`）；新鍵一律接在期中鍵後面。
 */
import { z } from "zod";
import {
  type Endpoint,
  type FixtureManifest,
  Count,
  DateTime,
  Id,
  KeypointName,
  Ms,
  NumTable,
  Op,
  Ratio01,
  RelPath,
  RelPathOrUrl,
  RepNo,
  SchemaVersion,
  Seconds,
  Side,
  Str,
  Unit,
  ValueStatus,
  View,
} from "./common.ts";

const Deg = z.number().nullable();

/** 誰觸發了規則：primary（主條件）或 or:<feature>（「或」條件）。報告的檢查清單也用。 */
export const TriggeredBy = Str.regex(/^(primary|or:[a-z0-9_]+)$/, { error: "triggered_by 要是 primary 或 or:<feature>" });

/** 每條規則在這一下的結果（D2d 步驟 2 產生）。 */
export const RuleCheck = z
  .strictObject({
    rule_id: Id,
    status: z.enum(["flagged", "ok", "unobservable"]),
    reason: z.enum(["view_not_supported", "joint_out_of_frame", "low_confidence"]).nullable(),
    feature: Id,
    op: Op,
    threshold: z.number(),
    value: z.number().nullable(),
    triggered_by: TriggeredBy.nullable(),
  })
  .superRefine((c, ctx) => {
    if ((c.status === "unobservable") !== (c.reason !== null))
      ctx.addIssue({ code: "custom", path: ["reason"], message: "status 是 unobservable 時才有 reason，其他時候填 null" });
    if ((c.status === "flagged") !== (c.triggered_by !== null))
      ctx.addIssue({ code: "custom", path: ["triggered_by"], message: "status 是 flagged 時才有 triggered_by，其他時候填 null" });
  });

export const RepRow = z
  .strictObject({
    // ---- 期中 18 欄（順序不變）----
    rep: RepNo,
    exercise: Id,
    side: Side,
    t_start: Seconds,
    t_end: Seconds,
    counted: z.boolean(),
    reject_reason: Id.nullable(),
    min_elbow: Deg,
    max_elbow: Deg,
    shoulder_rise: z.number().nullable(),
    trunk_swing_deg: Deg,
    body_line_deg: Deg,
    min_knee: Deg,
    keypoint_conf: Ratio01.nullable(),
    view: View,
    view_confidence: Ratio01.nullable(),
    visible_joints: z.array(KeypointName),
    flags: z.array(Id),
    // ---- 期末新增 ----
    metrics: NumTable,
    rule_checks: z.array(RuleCheck),
  })
  // 規則條件（主要＋or）用到的特徵值放在頂層，名字＝特徵名（例 upper_arm_range_deg）。
  // 證據只認頂層的純量（D6a、查核 C5），所以多的頂層欄位只收數字或 null（PM 12/11，ROY-687）
  .catchall(z.number().nullable())
  .refine((r) => r.t_start <= r.t_end, { path: ["t_end"], message: "t_end 不能早於 t_start" })
  .meta({ id: "rep_row" });

/** 關鍵幀：一下 3 張，只存參照（D2a3 產生）。`id` 給取圖端點用。 */
export const Keyframe = z.strictObject({
  id: Id,
  rep: RepNo,
  role: z.enum(["bottom", "mid", "top"]),
  frame_idx: z.int().min(0),
  t_sec: Seconds,
  ref: RelPath,
  w: z.int().min(1),
  h: z.int().min(1),
  sha256: z.string().regex(/^[0-9a-f]{64}$/, { error: "sha256 要是 64 個小寫十六進位字元" }),
}).meta({ id: "keyframe" });

/**
 * 面板要顯示的指標說明；固定是陣列。label、description 是英文（D13 指標檔的 NAME、DESCRIPTION），
 * 中文由前端照 key 對字串。null_reason：為什麼這個指標會是 null；算失敗記 compute_error。
 */
export const MetricMeta = z.strictObject({
  key: Id,
  label: Str,
  unit: Unit,
  description: Str,
  null_reason: z.enum(["view_not_front", "low_confidence", "too_few_reps", "compute_error"]).nullable(),
});

/** 取景檢查（D2d 產生）。後端只給代碼，前端用 hint_code 對字串。 */
export const Framing = z.strictObject({
  ok: z.boolean(),
  parts: z.strictObject({ head: Ratio01, hips: Ratio01, feet: Ratio01 }),
  hint_code: z.enum(["move_camera_back"]).nullable(),
  min_ratio: Ratio01,
  basis: ValueStatus,
});

/** 這一組從哪裡算到哪裡（D2d 產生）。 */
export const SetBounds = z
  .strictObject({ t_start: Seconds, t_end: Seconds, method: Id, basis: ValueStatus })
  .refine((b) => b.t_start <= b.t_end, { path: ["t_end"], message: "t_end 不能早於 t_start" });

/** 影片網址：http(s) URL 或 API 路徑（`/api/sessions/{session_id}/video`），不能是主機上的檔案路徑。 */
const VideoUrl = Id.regex(/^(?:https?:\/\/|\/api\/)/, { error: "video_url 要是 http(s) URL 或 /api/ 路徑" });

export const Session = z
  .strictObject({
    // ---- 期中 10 鍵（順序不變）----
    session_id: Id,
    source: z.strictObject({
      type: z.enum(["upload", "live", "mock", "fixture"]),
      path_or_url: RelPathOrUrl.nullable(),
      license: Str.nullable(),
    }),
    exercise: Id,
    model: z.strictObject({ pose: Id, onnx: Str.nullable(), threads: z.int().min(1).nullable() }),
    rules_version: Id,
    counter_mode: z.enum(["hysteresis", "single_threshold"]),
    summary: z.strictObject({
      reps_counted: Count,
      reps_rejected: Count,
      duration_sec: Seconds,
      dominant_view: View,
      mean_keypoint_conf: Ratio01.nullable(),
    }),
    reps: z.array(RepRow),
    unobservable: z.array(Id),
    perf: z.strictObject({
      e2e_fps: z.number().min(0).nullable(),
      pose_ms_p50: z.number().min(0).nullable(),
      pose_ms_p95: z.number().min(0).nullable(),
      // 期末新增（D2a2）：骨架與計次兩站各花了幾毫秒。選填：期中只輸出前 3 欄，可以不出現
      pose_ms_total: Ms.nullable().optional(),
      count_ms_total: Ms.nullable().optional(),
    }),
    // ---- 期末新增 ----
    schema_version: SchemaVersion,
    user_id: Id,
    created_at: DateTime,
    keyframes: z.array(Keyframe),
    set_metrics: NumTable,
    metrics_meta: z.array(MetricMeta),
    framing: Framing.nullable(),
    set_bounds: SetBounds.nullable(),
    series_ref: RelPath.nullable(),
    media: z.strictObject({ video_url: VideoUrl.nullable(), expires_at: DateTime.nullable() }),
  })
  .superRefine((s, ctx) => {
    const issue = (path: (string | number)[], message: string) =>
      ctx.addIssue({ code: "custom", path, message });
    const reps = new Set<number>();
    s.reps.forEach((r, i) => {
      if (reps.has(r.rep)) issue(["reps", i, "rep"], `rep ${r.rep} 重複`);
      reps.add(r.rep);
    });
    const counted = s.reps.filter((r) => r.counted).length;
    if (s.summary.reps_counted !== counted)
      issue(["summary", "reps_counted"], `reps_counted 是 ${s.summary.reps_counted}，reps 裡 counted 的有 ${counted} 下`);
    if (s.summary.reps_rejected !== s.reps.length - counted)
      issue(["summary", "reps_rejected"], `reps_rejected 是 ${s.summary.reps_rejected}，reps 裡沒計入的有 ${s.reps.length - counted} 下`);
    const kfIds = new Set<string>();
    const kfRoles = new Set<string>();
    s.keyframes.forEach((k, i) => {
      if (kfIds.has(k.id)) issue(["keyframes", i, "id"], `關鍵幀 id ${k.id} 重複`);
      kfIds.add(k.id);
      if (kfRoles.has(`${k.rep}:${k.role}`)) issue(["keyframes", i, "role"], `第 ${k.rep} 下的 ${k.role} 重複`);
      kfRoles.add(`${k.rep}:${k.role}`);
      if (!reps.has(k.rep)) issue(["keyframes", i, "rep"], `rep ${k.rep} 不在 reps 裡`);
    });
    const metaKeys = new Set<string>();
    s.metrics_meta.forEach((m, i) => {
      if (metaKeys.has(m.key)) issue(["metrics_meta", i, "key"], `指標 ${m.key} 重複`);
      metaKeys.add(m.key);
    });
    for (const k of Object.keys(s.set_metrics))
      if (!metaKeys.has(k)) issue(["set_metrics", k], `指標 ${k} 沒有寫在 metrics_meta`);
    s.reps.forEach((r, i) => {
      for (const k of Object.keys(r.metrics))
        if (!metaKeys.has(k)) issue(["reps", i, "metrics", k], `指標 ${k} 沒有寫在 metrics_meta`);
    });
  });

/** 匯出檔的 $defs 會有 Session、rep_row（每一下）、keyframe（關鍵幀）；後兩個給命名表與後端單獨引用。 */
export const schemas = { Session, rep_row: RepRow, keyframe: Keyframe };

/** CLI／Python `contract_check --schema <名>` 用的名字 → schema 名。 */
export const contractNames = { session: "Session" };

export const endpoints: Endpoint[] = [
  { method: "GET", path: "/api/sessions/{session_id}", status: 200, response: "Session", fixtures: ["bicep_curl.json"] },
  {
    method: "GET",
    path: "/api/sessions/{session_id}/keyframes/{keyframe_id}",
    status: 200,
    response: null,
    fixtures: [],
    content_type: "image/*",
    note: "回 JPEG（mock 回 SVG 占位圖）；keyframe_id＝keyframes[].id",
  },
  {
    method: "GET",
    path: "/api/sessions/{session_id}/video",
    status: 200,
    response: null,
    fixtures: [],
    content_type: "video/*",
    optional: true,
    note: "回影片，要支援 Range（iPhone Safari 要 206）",
  },
];

export const fixtures: FixtureManifest = {
  "bicep_curl.json": "Session",
  "invalid/extra_score_key.json": { schema: "Session", expect: 'Unrecognized key: "score"' },
  "invalid/base64_in_keyframe_ref.json": { schema: "Session", expect: "$.keyframes[0].ref: 不能放影像或 base64 資料" },
  "invalid/length_unit_cm.json": { schema: "Session", expect: "$.metrics_meta[2].unit: Invalid option" },
  "invalid/absolute_keyframe_ref.json": { schema: "Session", expect: "$.keyframes[0].ref: 要是相對路徑" },
  "invalid/keyframe_rep_not_in_reps.json": { schema: "Session", expect: "$.keyframes[0].rep: rep 99 不在 reps 裡" },
  "invalid/unobservable_without_reason.json": { schema: "Session", expect: "$.reps[0].rule_checks[2].reason" },
  "invalid/metric_without_meta.json": { schema: "Session", expect: "power_w 沒有寫在 metrics_meta" },
  "invalid/series_ref_key_omitted.json": { schema: "Session", expect: "$.series_ref: 缺少必填鍵" },
  "invalid/file_url_keyframe_ref.json": { schema: "Session", expect: "$.keyframes[0].ref: 要是相對路徑" },
  "invalid/video_url_host_path.json": { schema: "Session", expect: "$.media.video_url: video_url 要是 http(s) URL" },
  "invalid/keyframe_duplicate_role.json": { schema: "Session", expect: "第 1 下的 bottom 重複" },
  "invalid/summary_count_mismatch.json": { schema: "Session", expect: "reps 裡 counted 的有 6 下" },
};
