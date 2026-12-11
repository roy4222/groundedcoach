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
| machine | TBD (Mac mini; the clips and model files are only on its data disk) |
| network | n/a |
| versions | TBD (Python, mediapipe, onnxruntime, MediaPipe model file, MoveNet variant) |
| date | TBD |
| commit | TBD |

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

Not measured yet. The run is on the Mac mini.
This machine (fenris-isaac) has no clips, and MediaPipe cannot load here: the system library libGLESv2 is missing, and system packages may not be installed on this machine.

| video | backend | before counted / rejected ("best") | after counted / rejected ("deepest") | diff | sides after |
|---|---|---|---|---|---|
| squat_side_bodyweight_barbelllogic | mediapipe | TBD | TBD | TBD | TBD |
| squat_side_bodyweight_barbelllogic | movenet | TBD | TBD | TBD | TBD |
| squat_side_air_squat_coachmisch | mediapipe | TBD | TBD | TBD | TBD |
| squat_side_air_squat_coachmisch | movenet | TBD | TBD | TBD | TBD |
| squat_34front_bodyweight_kimmerle | mediapipe | TBD | TBD | TBD | TBD |
| squat_34front_bodyweight_kimmerle | movenet | TBD | TBD | TBD | TBD |
| squat_34front_air_squat_sandburg | mediapipe | TBD | TBD | TBD | TBD |
| squat_34front_air_squat_sandburg | movenet | TBD | TBD | TBD | TBD |
| 5 curl clips × 2 backends | both | TBD | TBD | must be +0 | TBD |

Raw file: `raw/counts.csv`, written by the script.

ROY-684 is merged into this branch (merge commit c57d3cc), so `conf_min` already comes from the pose backend, not from the rules file.
So the one Mac mini run on this branch also counts as the rerun the ticket asks for.

## Conclusion

TBD until the Mac mini run.

Synthetic evidence so far (`tests/counting/test_squat_side.py`; 17 keypoints, not a video):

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
  If it happens, the next step is to lock the side for each rep, with state kept in the counter. That is not done here.
- The side of a rep is the side chosen most often in its frames (`RepCounter._emit`, shared with curl).
  The form checks of that rep (`min_knee` and others) use that side.
  If the side changes during the rep, the bottom frame can come from the other leg.
  Changing this also changes curl, so it is left for a separate ticket.
- Without hand-counted ground truth (ROY-712), "closer to MoveNet" is not the same as "correct".
