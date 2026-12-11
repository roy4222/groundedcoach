/**
 * 步驟 3 的測試：17 點順序照期中、6 下合成彎舉的範例過且各下有四個階段、軌跡兩種狀態都過。
 * 17 點抄自期中 `src/groundedcoach/schema/pose.py:11-16`（獨立來源）。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { z } from "zod";
import { Series } from "../src/series.ts";
import { parse } from "../scripts/lib.ts";

const FIX = join(import.meta.dirname, "..", "fixtures", "series");
const load = (f: string): any => JSON.parse(readFileSync(join(FIX, f), "utf8"));

const MIDTERM_KEYPOINTS = [
  "nose", "left_eye", "right_eye", "left_ear", "right_ear",
  "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
  "left_wrist", "right_wrist", "left_hip", "right_hip",
  "left_knee", "right_knee", "left_ankle", "right_ankle",
];

test("6 下合成彎舉：過、17 點順序照期中、每下四個階段都在、軌跡每下都有上升下放秒數", () => {
  const s = load("bicep_curl_6reps.json");
  const r = parse(Series, s);
  assert.equal(r.success, true, r.error?.message);
  assert.deepEqual(s.keypoint_names, MIDTERM_KEYPOINTS);
  assert.equal(s.reps.filter((r: any) => r.counted).length, 6);
  for (const rep of s.reps.filter((r: any) => r.counted))
    assert.deepEqual(rep.phases.map((p: any) => p.name).sort(), ["ascent", "bottom", "descent", "top"]);
  assert.ok(s.frames.length > 100 && s.frames.every((f: any) => f.kp.length === 17));
  assert.equal(s.track.available, true);
  assert.deepEqual(s.track.rep_times.map((t: any) => t.rep), s.reps.map((r: any) => r.rep));
});

test("同一個 session_id 的 series 和 session 範例時間軸一致（PR #21 審查 r1）", () => {
  const series = load("bicep_curl_6reps.json");
  const session = JSON.parse(readFileSync(join(FIX, "..", "session", "bicep_curl.json"), "utf8"));
  assert.equal(series.session_id, session.session_id);
  assert.equal(session.series_ref, `series/${series.session_id}.json`);
  assert.equal(series.duration_sec, session.summary.duration_sec);
  assert.deepEqual(
    series.reps.map((r: any) => [r.rep, r.counted, r.t_start, r.t_end]),
    session.reps.map((r: any) => [r.rep, r.counted, r.t_start, r.t_end]),
  );
  for (const kf of session.keyframes) {
    const rep = series.reps.find((r: any) => r.rep === kf.rep);
    assert.equal(rep.key_times[kf.role], kf.t_sec, `第 ${kf.rep} 下 ${kf.role}`);
    assert.ok(kf.t_sec <= series.duration_sec, `${kf.id} 超過影片長度`);
  }
});

test("軌跡還沒做好時：available false＋原因，points 空陣列", () => {
  const s = load("track_unavailable.json");
  assert.equal(parse(Series, s).success, true);
  assert.equal(s.track.available, false);
  assert.equal(typeof s.track.unavailable_reason, "string");
  assert.deepEqual([s.track.points, s.track.rep_times], [[], []]);
});

test("型別：keypoint_names 推得出 17 個固定字面值", () => {
  type Names = z.infer<typeof Series>["keypoint_names"];
  const len: Names["length"] = 17;
  const fifth: Names[5] = "left_shoulder";
  assert.deepEqual([len, fifth], [17, "left_shoulder"]);
});

test("keypoint_names 換了順序就擋", () => {
  const s = load("track_unavailable.json");
  [s.keypoint_names[1], s.keypoint_names[2]] = [s.keypoint_names[2], s.keypoint_names[1]];
  assert.equal(parse(Series, s).success, false);
});
