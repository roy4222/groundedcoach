/**
 * 逐幀序列（D2a4 的 SeriesObserver 產生）：每一幀的 17 點與角度、每一下的階段時間、手腕軌跡。
 * 這裡沒列的鍵後端不輸出。階段名照動作的意思（ascent／top／descent／bottom），後端依動作方向對應。
 */
import { z } from "zod";
import {
  type Endpoint,
  type FixtureManifest,
  Id,
  KEYPOINT_NAMES,
  KeypointName,
  Ratio01,
  RepNo,
  Seconds,
  Side,
  Str,
  Unit,
} from "./common.ts";

export const Phase = z.enum(["ascent", "top", "descent", "bottom"]);

/** 一個點：(y, x, score)，y／x 是畫面相對座標 0–1（期中 schema/pose.py 的 FramePose）。 */
const Point = z.tuple([Ratio01, Ratio01, Ratio01]);

/** 一幀。frame_idx、in_frame、counter_value、phase 是選填（可以不出現；出現時照這個型別）。 */
export const Frame = z.strictObject({
  t_sec: Seconds,
  kp: z.array(Point).length(17, { error: "kp 要剛好 17 點" }),
  angles: z.record(Id, z.number().nullable()),
  frame_idx: z.int().min(0).optional(),
  /** 17 個布林；MoveNet 沒有這個值時是 null。 */
  in_frame: z.array(z.boolean()).length(17).nullable().optional(),
  counter_value: z.number().nullable().optional(),
  phase: Phase.nullable().optional(),
});

/** 角度說明；marker、anchor、label 由動作外掛的選填 ANGLES_META 填，沒寫時 null。 */
export const AngleMeta = z.strictObject({
  key: Id,
  label: Str.nullable(),
  unit: Unit,
  /** 影片上的編號（①②③）。 */
  marker: Str.nullable(),
  /** 標在哪個關節。 */
  anchor: KeypointName.nullable(),
  side: Side.nullable(),
});

const Span = { t_start: Seconds, t_end: Seconds };

export const SeriesRep = z
  .strictObject({
    rep: RepNo,
    side: Side,
    counted: z.boolean(),
    ...Span,
    phases: z.array(z.strictObject({ name: Phase, ...Span })),
    key_times: z.strictObject({ bottom: Seconds.nullable(), mid: Seconds.nullable(), top: Seconds.nullable() }),
    /** 計次值到極值的時間。 */
    t_peak: Seconds.nullable().optional(),
  })
  .superRefine((r, ctx) => {
    const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path, message });
    const inside = (t: number) => t >= r.t_start && t <= r.t_end;
    if (r.t_start > r.t_end) issue(["t_end"], "t_end 不能早於 t_start");
    r.phases.forEach((p, i) => {
      if (p.t_start > p.t_end) issue(["phases", i, "t_end"], "階段的 t_end 不能早於 t_start");
      if (!inside(p.t_start) || !inside(p.t_end))
        issue(["phases", i], `階段 ${p.name}（${p.t_start}–${p.t_end}）超出這一下的起訖（${r.t_start}–${r.t_end}）`);
    });
    for (const k of ["bottom", "mid", "top"] as const) {
      const t = r.key_times[k];
      if (t !== null && !inside(t)) issue(["key_times", k], `${k} 的時間 ${t} 超出這一下的起訖`);
    }
    if (r.t_peak != null && !inside(r.t_peak)) issue(["t_peak"], `t_peak ${r.t_peak} 超出這一下的起訖`);
  });

/** 手腕（之後換啞鈴）軌跡；座標是畫面相對座標 0–1，不放公尺。 */
export const Track = z
  .strictObject({
    available: z.boolean(),
    source: z.enum(["wrist", "dumbbell"]),
    points: z.array(z.strictObject({ t_sec: Seconds, x: Ratio01, y: Ratio01 })),
    /** 每一下上升與下放各幾秒。 */
    rep_times: z.array(z.strictObject({ rep: RepNo, ascent_sec: Seconds.nullable(), descent_sec: Seconds.nullable() })),
    unavailable_reason: Id.nullable(),
  })
  .superRefine((t, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    if (t.available === (t.unavailable_reason !== null))
      issue("unavailable_reason", "available 是 false 時才有 unavailable_reason，其他時候填 null");
    if (!t.available && (t.points.length > 0 || t.rep_times.length > 0))
      issue("points", "available 是 false 時 points、rep_times 要是空陣列");
  })
  .meta({ id: "track" });

export const Series = z
  .strictObject({
    session_id: Id,
    fps: z.number().positive(),
    /** 每秒存幾筆（可降到 15，前端內插）。 */
    sample_fps: z.number().positive(),
    duration_sec: Seconds,
    keypoint_names: z.tuple(KEYPOINT_NAMES.map((n) => z.literal(n)) as unknown as [z.ZodLiteral<string>]),
    frames: z.array(Frame),
    angle_meta: z.array(AngleMeta),
    reps: z.array(SeriesRep),
    track: Track,
  })
  .superRefine((s, ctx) => {
    const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path, message });
    if (s.sample_fps > s.fps) issue(["sample_fps"], "sample_fps 不能大於 fps");
    const meta = new Set(s.angle_meta.map((a) => a.key));
    s.frames.forEach((f, i) => {
      const prev = s.frames[i - 1];
      if (prev && f.t_sec <= prev.t_sec) issue(["frames", i, "t_sec"], "t_sec 要遞增");
      for (const k of Object.keys(f.angles)) if (!meta.has(k)) issue(["frames", i, "angles", k], `角度 ${k} 沒有寫在 angle_meta`);
    });
    const reps = new Set<number>();
    s.reps.forEach((r, i) => {
      if (reps.has(r.rep)) issue(["reps", i, "rep"], `第 ${r.rep} 下重複`);
      reps.add(r.rep);
    });
    s.track.rep_times.forEach((r, i) => {
      if (!reps.has(r.rep)) issue(["track", "rep_times", i, "rep"], `第 ${r.rep} 下不在 reps 裡`);
    });
  });

export const schemas = { Series, track: Track };
export const contractNames = { series: "Series" };

export const endpoints: Endpoint[] = [
  {
    method: "GET",
    path: "/api/sessions/{session_id}/series",
    status: 200,
    response: "Series",
    fixtures: ["bicep_curl_6reps.json", "track_unavailable.json"],
  },
];

export const fixtures: FixtureManifest = {
  "bicep_curl_6reps.json": "Series",
  "track_unavailable.json": "Series",
  "invalid/kp_16_points.json": { schema: "Series", expect: "$.frames[0].kp: kp 要剛好 17 點" },
  "invalid/phase_name_concentric.json": { schema: "Series", expect: "$.reps[0].phases[0].name: Invalid option" },
  "invalid/phase_outside_rep.json": { schema: "Series", expect: "超出這一下的起訖" },
  "invalid/track_unit_meters.json": { schema: "Series", expect: 'Unrecognized key: "unit"' },
  "invalid/keypoint_names_reordered.json": { schema: "Series", expect: "$.keypoint_names[1]" },
  "invalid/angle_without_meta.json": { schema: "Series", expect: "角度 knee_angle_right 沒有寫在 angle_meta" },
};
