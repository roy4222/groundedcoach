# D2b_squat_side: squat side choice "best" vs "deepest" on the 9 comparison clips (ROY-713)

## Question

In the ROY-670 (D2b2) comparison, MediaPipe counted 8 fewer squats than MoveNet on the barbelllogic clip.
Squat used `side_policy: "best"` (the side with the higher mean keypoint score). MediaPipe scores both legs at about 1.0.
So "best" kept picking the right leg, which points at the camera and is foreshortened (2D knee angle about 170°).
That leg never went below the 130° bottom threshold.
Does the new `side_policy: "deepest"` fix this without changing the MoveNet counts or the curl counts?

Pass condition (proposed):
- barbelllogic with MediaPipe counts within 1 rep of MoveNet.
- No MoveNet squat count changes by more than 1.
- Curl counts are identical before and after (curl uses `"min"`; the script fails if any curl row changes).

## Setup

| Item | Value |
|---|---|
| machine | Mac mini, Apple M4, 24 GB (Mac16,10). Other jobs ran at the same time (load average about 9 on 10 cores); no timings are reported here, so this does not change the counts. |
| network | n/a (the MediaPipe model file was already on the data disk; the fetch script only checked its sha256) |
| versions | macOS 26.2 arm64, Python 3.13.12, mediapipe 1.3.0, onnxruntime 1.31.1, opencv 5.0.0, numpy 2.5.4. Backends at their defaults, the same as the ROY-670 comparison: `mediapipe_full` (`mediapipe/pose_landmarker_full.task`, sha256 `4eaa5eb7a983…`) and `movenet_thunder` (`115T/model_float32.onnx`, sha256 `27b253e0606f…`). |
| date | 2026-12-11, 13:52–14:02 +0800 |
| commit | `80bc62d` (clean worktree) |

Rule change in `src/groundedcoach/exercises/squat/rules.json` (rules_version 0.1.0 → 0.2.0):

- Before: `"side_policy": "best"`, which picks the visible side with the higher `side_conf` (mean score of hip, knee and ankle).
- After: `"side_policy": "deepest"`, `"side_conf_margin": 0.1` (proposed).
  1. Keep the visible sides whose `side_conf` is within 0.1 of the best side.
  2. Of those, take the side that is further into the rep. For squat (`down_then_up`) that is the smaller knee angle.

Why this rule:

- In a squat both knees bend together. A leg that points at the camera looks almost straight in 2D.
  So the leg that looks more bent is the one closer to a side view, whose 2D angle is closer to the real angle.
- When one leg is much less certain (MoveNet side view, far leg hidden), only the confident leg is left.
  The result is then the same as "best", and the hidden leg cannot add extra reps.
  Plain `"min"` can add them. The unit test `test_movenet_like_deepest_same_as_best` shows this on synthetic keypoints.
- The choice is made per frame and needs no state. Upload (`pipeline.analyze_video`) and the ROY-684 frame core
  call the same `counter_feature`, so both pick up the change.

Command:

```bash
uv run python experiments/D2b_squat_side/run.py --videos $GC_VIDEO_DIR --backends mediapipe,movenet
```

As run on the Mac mini (`GC_DATA_DIR` set to the data disk, no other `GC_*` variables set):

```bash
uv sync --extra dev
GC_DATA_DIR=$GC_DATA_DIR scripts/fetch_pose_models.sh full
# ok (already there): .../models/models/mediapipe/pose_landmarker_full.task   (exit 0)
GC_DATA_DIR=$GC_DATA_DIR uv run --no-sync python experiments/D2b_squat_side/run.py \
    --videos $GC_DATA_DIR/test_videos --backends mediapipe,movenet
# wrote experiments/D2b_squat_side/raw/counts.csv (18 row(s))   (exit 0)
```

The `mediapipe` backend is ROY-670 (D2b1), merged into this branch (merge commit e62cca4).
Its model file is not in the repo: run `scripts/fetch_pose_models.sh full` first.

The script runs pose inference once per (clip, backend) and records the poses.
It counts them twice through `pipeline.analyze_video`:

- Before: a copy of the repo rules with squat set back to "best", passed as `analyze_video(rules=...)`.
- After: the repo's rules.

Both counts use the same keypoints.

Inputs: the 9 CC BY clips of the ROY-670 comparison (5 curl, 4 squat), listed in `docs/standards/SOURCES.md`.
`GC_VIDEO_DIR` points at the data disk. The clips are not in the repo.

## Numbers

Measured on the Mac mini (Setup above). The table is the script's own output, copied as printed.
Counts are reps; "rejected" is reps the counter saw but did not count; "sides after" is counted reps per side.

| video | backend | before (counted / rejected) | after (counted / rejected) | diff | sides after |
|---|---|---|---|---|---|
| bicep_curl_front_alternating_amandaking | mediapipe_full | 11 / 2 (min) | 11 / 2 (min) | +0 | left:7 right:4 |
| bicep_curl_front_alternating_amandaking | movenet_thunder | 12 / 1 (min) | 12 / 1 (min) | +0 | left:6 right:6 |
| bicep_curl_front_half_full_isohold_emily | mediapipe_full | 2 / 2 (min) | 2 / 2 (min) | +0 | left:2 |
| bicep_curl_front_half_full_isohold_emily | movenet_thunder | 3 / 1 (min) | 3 / 1 (min) | +0 | left:3 |
| bicep_curl_front_alternating_fitnessyard | mediapipe_full | 8 / 0 (min) | 8 / 0 (min) | +0 | left:4 right:4 |
| bicep_curl_front_alternating_fitnessyard | movenet_thunder | 6 / 1 (min) | 6 / 1 (min) | +0 | left:3 right:3 |
| bicep_curl_34side_dumbbell_kimmerle | mediapipe_full | 10 / 0 (min) | 10 / 0 (min) | +0 | right:10 |
| bicep_curl_34side_dumbbell_kimmerle | movenet_thunder | 10 / 0 (min) | 10 / 0 (min) | +0 | left:1 right:9 |
| bicep_curl_34side_hammer_kimmerle | mediapipe_full | 9 / 0 (min) | 9 / 0 (min) | +0 | right:9 |
| bicep_curl_34side_hammer_kimmerle | movenet_thunder | 9 / 0 (min) | 9 / 0 (min) | +0 | left:4 right:5 |
| squat_side_bodyweight_barbelllogic | mediapipe_full | 3 / 0 (best) | 7 / 1 (deepest) | +4 | left:5 right:2 |
| squat_side_bodyweight_barbelllogic | movenet_thunder | 11 / 3 (best) | 7 / 1 (deepest) | -4 | left:5 right:2 |
| squat_side_air_squat_coachmisch | mediapipe_full | 3 / 0 (best) | 2 / 1 (deepest) | -1 | right:2 |
| squat_side_air_squat_coachmisch | movenet_thunder | 3 / 0 (best) | 2 / 1 (deepest) | -1 | right:2 |
| squat_34front_bodyweight_kimmerle | mediapipe_full | 10 / 0 (best) | 10 / 0 (deepest) | +0 | left:10 |
| squat_34front_bodyweight_kimmerle | movenet_thunder | 10 / 0 (best) | 10 / 0 (deepest) | +0 | left:10 |
| squat_34front_air_squat_sandburg | mediapipe_full | 26 / 0 (best) | 26 / 0 (deepest) | +0 | right:26 |
| squat_34front_air_squat_sandburg | movenet_thunder | 25 / 1 (best) | 25 / 1 (deepest) | +0 | left:18 right:7 |

Sides before ("best"), from `raw/counts.csv`, for the squat rows whose side changed:

| video | backend | sides before | sides after |
|---|---|---|---|
| squat_side_bodyweight_barbelllogic | mediapipe_full | right:3 | left:5 right:2 |
| squat_side_bodyweight_barbelllogic | movenet_thunder | left:9 right:2 | left:5 right:2 |
| squat_side_air_squat_coachmisch | both | left:3 | right:2 |
| squat_34front_bodyweight_kimmerle | both | right:10 | left:10 |
| squat_34front_air_squat_sandburg | movenet_thunder | left:21 right:4 | left:18 right:7 |

Check against the pass condition (proposed) in Question:

| condition | result | numbers |
|---|---|---|
| barbelllogic with MediaPipe within 1 rep of MoveNet | met if compared with MoveNet after; not met if compared with MoveNet before | after: 7 vs 7 (0). MediaPipe after vs MoveNet before: 7 vs 11 (-4) |
| no MoveNet squat count changes by more than 1 | **not met** | barbelllogic 11 → 7 (-4). coachmisch 3 → 2 (-1), kimmerle 10 → 10, sandburg 25 → 25 |
| curl counts identical before and after | met | 10 of 10 curl rows +0; the script's curl check passed (exit 0) |

Other squat clips, MediaPipe minus MoveNet (counted): coachmisch 0 before / 0 after, kimmerle 0 / 0, sandburg +1 / +1.
Rejected went up on coachmisch (0 → 1 on both backends) and on barbelllogic with MediaPipe (0 → 1); it went down on barbelllogic with MoveNet (3 → 1).
The script does not record reject reasons.

Reproduction check: every "before" cell (counted and rejected, all 18 rows) equals Table 1 of
`experiments/D2b2_pose_backend_compare/RESULT.md` (ROY-670, run on a Mac16,10 at commit `8037f8f`).

Raw file: `raw/counts.csv`, written by the script (18 rows, one per clip and backend; `frames` is the number of poses).

ROY-684 is merged into this branch (merge commit c57d3cc), so `conf_min` already comes from the pose backend, not from the rules file.
So the one Mac mini run on this branch also counts as the rerun the ticket asks for.

### Against the AI-judged reference counts (ROY-712)

The reference is `experiments/D2b2_pose_backend_compare/truth_counts.csv` (ROY-712).
It was judged by Claude (AI) from thumbnail sheets and is marked "AI判斷". It is not a human count;
the PM decided on 2026-12-11 that there is no human re-check. Curl rows did not change, so only the 4 squat clips are listed.

| video | reference (AI判斷) | mediapipe_full before → after | movenet_thunder before → after |
|---|---|---|---|
| squat_side_bodyweight_barbelllogic | 8 | 3 → 7 | 11 → 7 |
| squat_side_air_squat_coachmisch | 3 | 3 → 2 | 3 → 2 |
| squat_34front_bodyweight_kimmerle | 10 | 10 → 10 | 10 → 10 |
| squat_34front_air_squat_sandburg | 26 | 26 → 26 | 25 → 25 |
| sum of \|counted − reference\| | | 5 → 2 | 4 → 3 |

## Conclusion

Mostly yes. Against the AI-judged reference, "deepest" lowers the total squat error on both backends:
MediaPipe from 5 to 2 reps, MoveNet from 4 to 3 reps. Curl counts did not change.

- barbelllogic (reference 8): MediaPipe 3 → 7 and MoveNet 11 → 7, so both backends now agree and are 1 rep short.
  The old MoveNet 11 was 3 too many. So the failed proposed condition "no MoveNet squat count changes by more than 1"
  fails because MoveNet stopped over-counting, not because "deepest" broke a correct count.
- coachmisch (reference 3): both backends went from 3 counted / 0 rejected (correct) to 2 counted / 1 rejected.
  This is the one regression. The script does not record reject reasons, so why that rep is now rejected is not known.
- kimmerle and sandburg: no change.

Next (not done here): find out why one coachmisch rep is now rejected (record reject reasons),
and decide whether to lock the side for each rep (see Limits).

Synthetic evidence (`tests/counting/test_squat_side.py`; 17 keypoints, not a video):

- MediaPipe-like keypoints (both legs about 0.99, right leg about 170° all the time):
  - "best" counts 0 of 5.
  - "deepest" counts 5 of 5, all on the left leg, through `analyze_video`.
- MoveNet-like keypoints (near leg 0.8, far leg 0.4 and jumping to 100° while standing):
  - "deepest" picks the same side as "best" on every frame, and both count 5.
  - "min" counts more than 5.

Limits:

- The margin 0.1 is proposed, not calibrated.
  MediaPipe visibility and MoveNet scores do not mean the same thing (see ROY-670).
- If both legs are equally confident and the hidden leg jumps, "deepest" can still follow it.
  For an extra counted rep, that leg must stay below 130° for at least 3 frames, and the whole dip must last at least 0.5 s.
  The real-clip run is what shows whether that happens: watch `rejected` and any count above MoveNet.
  On these 4 squat clips, MediaPipe after is never further above MoveNet than before (sandburg +1 both times).
  If it happens, the next step is to lock the side for each rep, with state kept in the counter. That is not done here.
- The side of a rep is the side chosen most often in its frames (`RepCounter._emit`, shared with curl).
  The form checks of that rep (`min_knee` and others) use that side.
  If the side changes during the rep, the bottom frame can come from the other leg.
  Changing this also changes curl, so it is left for a separate ticket.
- The reference counts are an AI judgement ("AI判斷"), not a human count. They decide 7 vs 11 on barbelllogic
  only as far as that judgement is right.
- 4 squat clips are a small sample. The error totals above are counts on these clips, not a rate.
