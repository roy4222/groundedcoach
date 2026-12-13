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

## Fields

| Field | Type | Meaning |
|---|---|---|
| `$schema` | string, optional | `"./motion.schema.json"`, for editor checks |
| `id` | `^[a-z][a-z0-9_]*$` | Exercise id, same as the backend (`bicep_curl`). The file name is `<id>.json` |
| `name` | `{ "en", "zh" }` | Display name |
| `source` | `{ "url", "read_at" }` | Where the form comes from. Same shape as the standards sources (`docs/standards/README.md`); `read_at` is `YYYY-MM-DD` |
| `loop_sec` | number, > 0 and ≤ 60 | Seconds for one rep (phase 0 to 1) |
| `prop` | object or `null` | What the figure holds: `kind` (`dumbbell`), `hands` (`both`, `left`, `right`), `grip` (`supinated` = palms forward, `neutral`, `pronated`) |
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
| `applyPose(rig, rotations)` | `pose.ts` | Sets the figure's joints; unlisted joints go back to rest |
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

## Changing the format

The 3D line owns this format. To change it, open a ticket, edit `motion-format.ts`, re-run the export
and update this file.
