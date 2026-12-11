# Motion files

One JSON file per exercise: `motions/<id>.json`. Each file stores a few key poses of the 3D figure
as joint angles. The demo player, the common-mistake versions and the standard-pose overlay all read
the same file.

The format is defined in `src/web/src/preview/motion-format.ts`. `motion.schema.json` is exported from
it — do not edit it by hand:

```bash
node src/web/scripts/export-motion-schema.ts   # from the repo root, Node 22.18+
```

`npm --prefix src/web test -- src/preview` checks every file in this folder and fails if
`motion.schema.json` is out of date.

The backend catalog points here: `motion_id` in `src/groundedcoach/exercises/<id>/catalog.json` is the
motion's id (the same as the exercise folder name), or `null` when there is no motion yet. The same
test fails if a `motion_id` has no file here.

## Fields

| Field | Type | Meaning |
|---|---|---|
| `$schema` | string, optional | `"./motion.schema.json"`, for editor checks |
| `id` | `^[a-z][a-z0-9_]*$` | Exercise id, same as the backend (`bicep_curl`). The file name is `<id>.json` |
| `name` | `{ "en", "zh" }` | Display name |
| `source` | `{ "url", "read_at" }` | Where the form comes from. Same shape as the standards sources (`docs/standards/README.md`); `read_at` is `YYYY-MM-DD` |
| `loop_sec` | number, > 0 and ≤ 60 | Seconds for one rep (phase 0 to 1) |
| `prop` | object or `null` | What the figure holds: `kind` (`dumbbell`), `hands` (`both` = one in each hand, `left`, `right`), `grip` (`supinated` = palms forward, `neutral`, `pronated`, `goblet` = one upright dumbbell held at the chest with both hands; needs `hands: both`). The figure shows only the dumbbells listed here |
| `keyframes` | array, at least 2 | Key poses, see below |
| `errors` | array | Common-mistake versions, see [Common mistakes](#common-mistakes). Ids must be unique |

A file must be at most **5120 bytes**. The schema cannot express this; `parseMotion` checks it.

## Keyframes

```json
{ "phase": 0.5, "joints": { "left_elbow": [-140, 0, 0], "right_elbow": [-140, 0, 0] } }
```

- `phase` is the progress through one rep, `0 <= phase < 1`. The first keyframe is at 0 and phases
  strictly increase. After the last keyframe the motion blends back into the first one at phase 1,
  so every motion loops.
- `joints` lists only the joints that move. A joint not listed in a keyframe is in the rest pose there.
  Names come from `src/web/src/preview/joints.ts`; any other name is rejected.
- Angles are `[x, y, z]` Euler angles in **integer degrees**, `-180` to `180`, XYZ order (three.js
  default), relative to the rest pose, in the parent joint's frame.
- Rest pose: standing, arms hanging at the sides, palms forward. The figure faces `+z`, `+y` is up and
  the figure's own left is `+x`. Bending the elbow (curling) is a **negative x** rotation.
- Between two keyframes the pose moves at a constant rate with spherical interpolation, along the
  shorter way round. Keep each joint's change between neighbouring keyframes well under 180°; split a
  bigger move into more keyframes.
- Feet stay on the ground: after the angles are applied, the whole figure (the `pelvis` position) is moved
  so the lower foot's sole is at `y = 0` and its ankle is back where it stands in the rest pose
  (`planting.ts`). There is no general inverse kinematics: to keep a foot flat, make `hip + knee + ankle`
  add up to zero (plus `pelvis` when the pelvis tilts). Motions that do not move the legs are unchanged.
- The elbow bends about its own `x` axis. Turn the palm with the wrist's `y` angle (forearm twist), not the
  shoulder's, or the elbow bends sideways.

## Common mistakes

Each entry in `errors` is the correct motion with some joints overridden and drawn red:

```json
{
  "id": "upper_arm_swing",
  "rule_id": "upper_arm_swing",
  "name": { "en": "Upper arms swing", "zh": "上臂晃動" },
  "highlight": ["left_shoulder", "right_shoulder"],
  "overrides": [
    { "phase": 0, "joints": { "left_shoulder": [12, 0, 0], "right_shoulder": [12, 0, 0] } },
    { "phase": 0.5, "joints": { "left_shoulder": [-50, 0, 0], "right_shoulder": [-50, 0, 0] } }
  ]
}
```

| Field | Meaning |
|---|---|
| `id` | Error id, used by `setMode('error', id)` |
| `rule_id` | The backend form check this mistake breaks: a `form_checks[].id` in `src/groundedcoach/exercises/<motion id>/rules.json`. `checkErrorRules` rejects any other id; `playback.test.ts` runs it on every motion file |
| `name` | Display name `{ en, zh }` |
| `highlight` | Joints drawn red: the body part hanging from each joint (`left_shoulder` = left upper arm, `left_wrist` = left hand and dumbbell). At least one |
| `overrides` | Keyframes with the same rules as `keyframes`. A joint listed in any override keyframe follows the overrides for the whole loop (unlisted in one override keyframe = rest pose there); every other joint follows the correct keyframes |

The error must change the pose, not just the colour: the tests check that the overridden joints differ and
that the mistake crosses the rule's threshold where it can be measured (for `upper_arm_swing`: the upper-arm
angle range seen from the side is over 35°; the correct version stays under 5°).

## Code

| Function | File | Returns |
|---|---|---|
| `parseMotion(text)` | `motion-format.ts` | The motion, or throws `MotionFormatError` naming each problem and where it is |
| `sample(motion, phase)` | `sampler.ts` | Each joint's rotation (quaternion). `phase` wraps, so 1 equals 0 |
| `poseToJointPositions(motion, phase)` | `pose.ts` | Each joint's 3D position in figure space (feet at `y = 0`, about 2.2 units tall). No screen needed |
| `applyPose(rig, rotations)` | `pose.ts` | Sets the figure's joints (unlisted joints go back to rest), then keeps the feet on the ground |
| `plantFeet(rig)`, `footContacts(rig)` | `planting.ts` | Moves the figure so the lower foot is on the ground where it stood; each foot's sole height, ankle position and direction. The lower foot is picked again every frame, so a motion where the feet take turns (a lunge) would jump when they swap |
| `setProp(rig, prop)` | `rig.ts` | Shows the dumbbells the motion's `prop` lists (the engine calls it in `setMotion`) |
| `sampleError(motion, error, phase)` | `sampler.ts` | Like `sample`, for a common-mistake version |
| `checkErrorRules(motion, ruleIds)` | `motion-format.ts` | Throws `MotionFormatError` if an error's `rule_id` is not in `ruleIds` |
| `PreviewEngine` | `engine.ts` | Plays a motion in a loop by elapsed time: `setMotion`, `setMode('demo' \| 'error', id?)`, `setTempo`, `play`, `pause`; stops updating when the canvas is off-screen or the tab is hidden |
| `<ExercisePreview exerciseId mode size onReady />` | `ExercisePreview.tsx` | The React component (default export); loads three only when it mounts. Demo page: `/preview?move=<id>` |

## Tuning poses

Poses are set by hand, not converted from video (pose estimation is unreliable in depth). Open the dev
page and adjust the numbers in the URL, then copy them into the file:

```text
/preview-dev.html?spin=0&yaw=-90&move=bicep_curl&phase=0.5
/preview-dev.html?spin=0&yaw=-90&pose=left_elbow:-140,0,0;right_elbow:-140,0,0
```

`move` loads `motions/<move>.json` and plays it in a loop; `phase` stops it at that progress, and `pose`
overrides the listed joints with the same `[x, y, z]` angles (and also stops it). `mode=error` plays the
first common mistake (`error=<id>` picks another), `tempo=2` sets seconds per rep, `play=0` stops at 0,
`spin=0` turns off the turntable. `yaw=-90` shows the figure from its left side. Drag sideways to turn it.

## bicep_curl

Source: ACE, *4 Upper-body Movements for Beginners* (read 2026-12-11). The upper arms stay still and
only the elbows move (`docs/standards/form_standards.md` §1.1).

| Phase | Pose | Elbow angle (shoulder–elbow–wrist) |
|---|---|---|
| 0 | Bottom: arms almost straight (`-5`) | about 175° |
| 0.5 | Top: dumbbells up towards the shoulders (`-140`) | about 41° |

The rep counter in `src/groundedcoach/exercises/bicep_curl/rules.json` counts a rep below 70° and
above 150°; the tests check the figure stays inside those limits.

## goblet_squat

Source: ACE, *Goblet Squat* (read 2026-12-11): the dumbbell is held upright in front of the chest, elbows
close to the rib cage, lowering "until the hips are below the knees". Both hands cup the top of one
dumbbell (`grip: goblet`); the arms do not move.

| Phase | Pose |
|---|---|
| 0 | Standing |
| 0.5 | Bottom: thighs 10° below level (`hip -100`), shins leaning forward 35°, torso leaning forward 30° (`spine 30`) |

Common mistake `depth_shallow` (rule `depth_shallow` in `src/groundedcoach/exercises/goblet_squat/rules.json`):
the thighs stop 35° above level; the thighs (`left_hip`, `right_hip`) are red. `motions.test.ts` checks the
thigh angle (side view, as `features.py` measures it) against the rule, that the knee angle still crosses the
rep counter's thresholds, and that both soles stay at `y = 0` through the loop.

## shoulder_press

Source: Wrightington, Wigan and Leigh NHS leaflet *Shoulder Exercises Level 3*, item 5 Shoulder Press (read
2026-12-11): stand tall, weights at shoulder height with the elbows pointing to the sides, press up to straight
arms, keep the abs tight so the lower back does not arch. The backend's standards use the same leaflet; ACE has
no standing dumbbell version. Up first, then down.

| Phase | Pose |
|---|---|
| 0 | Dumbbells at shoulder height: upper arms out to the sides, elbows bent 90°, palms forward |
| 0.5 | Arms straight overhead |

Common mistake `lean_back` (rule `lean_back`): the torso (`spine`) leans back 30° at the top and is red.
`motions.test.ts` checks the lean against the rule and that the correct version does not break `no_lockout`,
`uneven_arms` or `drift_forward`.

## bent_over_row

Source: ACE, *Single-arm Row* (read 2026-12-11): the back is flat, the upper arm is pulled backwards close to
the body without rotating the torso. The backend's `bent_over_row` is this single-arm row
(`docs/standards/bent_over_row.md`, added by ROY-614). ACE rests the other knee and hand on a bench; the figure has no bench, so it
stands with the knees slightly bent (the standing variant in the standards doc) and rests its free hand on its
thigh. ACE's example rows with the right hand; the figure rows with the **left** (`hands: left`) because the
default camera sees the figure's left side, so the pull is not hidden behind the body.

| Phase | Pose |
|---|---|
| 0 | Hinged forward 70° at the hips (`pelvis 70`; the hips turn back so the legs stay upright), left arm hanging straight down |
| 0.5 | Left elbow pulled up past the back, forearm hanging down (elbow about 80°) |

Common mistake `torso_upright` (rule `torso_upright` in `src/groundedcoach/exercises/bent_over_row/rules.json`):
the hinge is only 30°; the torso (`spine`) is red. `motions_b.test.ts` checks the torso tilt median against the
rule, that the correct version does not break `trunk_swing` or `short_pull` (the elbow ends above the back
line, measured as `features.py` does), that both versions are counted, and that both feet stay down.

## lateral_raise

Source: ACE, *Lateral Raise* (read 2026-12-11): palms facing the body at the start, elbows slightly bent, raise
the dumbbells out to the sides "until your arms are level with your shoulders". The palms turn with the forearm
(`wrist` `y` ±90), so they face down at the top.

| Phase | Pose |
|---|---|
| 0 | Arms at the sides, dumbbells next to the thighs |
| 0.5 | Arms out to the sides at shoulder height (`shoulder z ±90`) |

Common mistake `raise_too_high` (rule `raise_too_high` in `src/groundedcoach/exercises/lateral_raise/rules.json`,
added by ROY-615): the arms go 40° above shoulder height and the upper arms are red. `motions_b.test.ts` checks
the elbow height (front view, as ROY-615's `features.py` measures it) against the rule and the rep counter, and
that the correct version does not break `elbow_bend_changes` or `momentum`.

## Changing the format

The 3D line owns this format. To change it, open a ticket, edit `motion-format.ts`, re-run the export
and update this file.
