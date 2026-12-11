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

type Literals<T extends readonly string[]> = { -readonly [K in keyof T]: z.ZodLiteral<T[K]> };
/** 17 點名稱，順序固定；型別推得出 17 個字面值。 */
const KeypointNames = z.tuple(KEYPOINT_NAMES.map((n) => z.literal(n)) as unknown as Literals<typeof KEYPOINT_NAMES>);

/**
 * 一個點：(y, x, score)，y／x 是畫面相對座標 0–1（期中 schema/pose.py 的 FramePose）。
 * 期中 vision/pose.py 的 unletterbox 沒有夾，點落在補邊時會略小於 0 或大於 1：後端寫入前要夾到 0–1。
 */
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
    const names = new Set<string>();
    r.phases.forEach((p, i) => {
      if (names.has(p.name)) issue(["phases", i, "name"], `階段 ${p.name} 重複`);
      names.add(p.name);
      const prev = r.phases[i - 1];
      if (prev && p.t_start < prev.t_end) issue(["phases", i, "t_start"], `階段 ${p.name} 和前一段 ${prev.name} 重疊或順序顛倒`);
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
    if (t.available && t.points.length === 0) issue("points", "available 是 true 時至少要有一個點");
    t.points.forEach((p, i) => {
      const prev = t.points[i - 1];
      if (prev && p.t_sec <= prev.t_sec) ctx.addIssue({ code: "custom", path: ["points", i, "t_sec"], message: "t_sec 要遞增" });
    });
    const seen = new Set<number>();
    t.rep_times.forEach((r, i) => {
      if (seen.has(r.rep)) ctx.addIssue({ code: "custom", path: ["rep_times", i, "rep"], message: `第 ${r.rep} 下重複` });
      seen.add(r.rep);
    });
  })
  .meta({ id: "track" });

export const Series = z
  .strictObject({
    session_id: Id,
    fps: z.number().positive(),
    /** 每秒存幾筆（可降到 15，前端內插）。 */
    sample_fps: z.number().positive(),
    duration_sec: Seconds,
    keypoint_names: KeypointNames,
    frames: z.array(Frame),
    angle_meta: z.array(AngleMeta),
    reps: z.array(SeriesRep),
    track: Track,
  })
  .superRefine((s, ctx) => {
    const issue = (path: (string | number)[], message: string) => ctx.addIssue({ code: "custom", path, message });
    if (s.sample_fps > s.fps) issue(["sample_fps"], "sample_fps 不能大於 fps");
    const meta = new Set<string>();
    s.angle_meta.forEach((a, i) => {
      if (meta.has(a.key)) issue(["angle_meta", i, "key"], `角度 ${a.key} 重複`);
      meta.add(a.key);
    });
    // duration_sec 可能被捨去到小數兩位，容許半幀的誤差
    const late = (path: (string | number)[], t: number) => {
      if (t > s.duration_sec + 0.5 / s.fps) issue(path, `時間 ${t} 超過影片長度 duration_sec ${s.duration_sec}`);
    };
    s.frames.forEach((f, i) => {
      const prev = s.frames[i - 1];
      if (prev && f.t_sec <= prev.t_sec) issue(["frames", i, "t_sec"], "t_sec 要遞增");
      late(["frames", i, "t_sec"], f.t_sec);
      for (const k of Object.keys(f.angles)) if (!meta.has(k)) issue(["frames", i, "angles", k], `角度 ${k} 沒有寫在 angle_meta`);
    });
    const reps = new Set<number>();
    s.reps.forEach((r, i) => {
      if (reps.has(r.rep)) issue(["reps", i, "rep"], `第 ${r.rep} 下重複`);
      reps.add(r.rep);
      const prev = s.reps[i - 1];
      if (prev && r.t_start < prev.t_end) issue(["reps", i, "t_start"], `第 ${r.rep} 下和前一下重疊或順序顛倒`);
      late(["reps", i, "t_end"], r.t_end);
    });
    s.track.points.forEach((p, i) => late(["track", "points", i, "t_sec"], p.t_sec));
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
  "invalid/frame_after_duration.json": { schema: "Series", expect: "$.frames[14].t_sec: 時間 40 超過影片長度" },
  "invalid/phase_duplicate_name.json": { schema: "Series", expect: "$.reps[0].phases[1].name: 階段 ascent 重複" },
  "invalid/phase_out_of_order.json": { schema: "Series", expect: "重疊或順序顛倒" },
  "invalid/angle_meta_duplicate.json": { schema: "Series", expect: "$.angle_meta[4].key: 角度 elbow_angle_right 重複" },
  "invalid/track_points_backwards.json": { schema: "Series", expect: "$.track.points[5].t_sec: t_sec 要遞增" },
  "invalid/track_rep_times_duplicate.json": { schema: "Series", expect: "$.track.rep_times[1].rep: 第 1 下重複" },
  "invalid/track_unavailable_with_points.json": { schema: "Series", expect: "available 是 false 時 points、rep_times 要是空陣列" },
  "invalid/track_available_without_points.json": { schema: "Series", expect: "$.track.points: available 是 true 時至少要有一個點" },
  "invalid/reps_overlap.json": { schema: "Series", expect: "$.reps[1].t_start: 第 2 下和前一下重疊或順序顛倒" },
};
