# X2_rule_baseline: how well the rules alone judge good or bad form on a public dataset (ROY-610)

> **Status: code and method are done; the real numbers are not run yet.** They need ROY-609 (X0)
> merged and must run on the machine that holds the X0 pose cache. The Numbers section says
> "not run yet" until then. That means TBD, not zero.
>
> Format: `experiments/_template/RESULT.md`.

## Question

How accurate are the mid-term form rules on their own at telling whether a whole video shows
good or bad form? The positive class is **bad**. We report precision, recall and F1 for each
exercise × camera view, on test subjects only.

- KPI (ROY-598 §2, provisional): F1 ≥ 0.7.
- Baseline: the dataset is about half good, half bad, so calling **every** video bad already
  gives F1 ≈ 0.67. Compare rule F1 with the "All-bad F1" column, not only with 0.7.
- The answer is the baseline for X1b (how much a decision model adds over rules). It also shows
  which thresholds need calibration.
- Also answered here: why the 12/10 run flagged "trunk swing" on every rep of a bicep-curl video,
  even though 4 reps had only 6.8–8.0° of trunk swing, below the 10° threshold.

## Setup

| Item | Value |
|---|---|
| machine | Real numbers: TBD (the desktop that holds the X0 cache). Code and offline tests: a Linux dev machine (Linux 6.17, x86_64) with no videos and no pose models. |
| network | n/a (reads local files only) |
| versions | Python 3.13.15 (uv), numpy 2.5.4. Pose backend comes from X0 `summary.json` (`movenet_thunder` for the full X0 run). Rules `rules_version` 0.1.0 for `bicep_curl` and `squat`. |
| date | Real run: TBD. Code and offline tests: 2026-12-11. |
| commit | Real run: TBD (this repo and the X0 commit). |

Commands, from the repo root:

```bash
uv run python experiments/X2_rule_baseline/run.py \
  --x0 ~/gc-mendeley/runs/x0 --cache-dir ~/gc-mendeley/runs/pose_cache
# run it twice: the last line, `x2: digest=<sha256>`, must be the same both times

uv run pytest experiments/X2_rule_baseline -q   # offline tests on a synthetic cache, no dataset needed
```

Without arguments, `run.py` reads `$GC_RUNS_DIR/x0_mendeley/`, the default X0 output, and its
`pose_cache/`. Exit code 0 means the run finished. Exit code 2 means a usage or data error, for
example a missing `manifest.csv` or `summary.json`, an empty cache, a `calibration.json` that does
not match `rules.json`, or missing markers in this file.

### Inputs

- **Dataset**: Mendeley "A Multi-View Raw Video Dataset of Seven Fitness Exercises with Good/Bad
  Form Labels", version 3, CC BY 4.0, DOI
  [10.17632/kgbb3yn47p.3](https://doi.org/10.17632/kgbb3yn47p.3). X0 prepares it
  (`experiments/X0_mendeley/RESULT.md`).
- **Labels** are whole-video good or bad only. There is no "which rep, what went wrong" label,
  so per-rep accuracy is TBD.
- **Only the X0 outputs are read**: `manifest.csv`, `summary.json` and the pose cache
  (`pose_cache/<backend>/*.npz`). No pose model is loaded. A video with no readable cache entry
  is counted as "no cache" and left out. It is never recomputed.
  - Cache files are matched by file name (`meta.video_name`).
  - If a name is missing or appears more than once, `--root <dataset>` makes `run.py` match by
    the video's sha256 instead.
- **Duplicate content is excluded.** PM decided this for Boss on 2026-12-11, in ROY-609. The
  dataset has 19 groups, 39 videos in total, where the video files are byte-identical but the
  labels conflict.
  - Each group is dropped as a whole, from calibration and from evaluation.
  - `run.py` reads the groups from `summary.json` → `duplicate_content`.
  - A `summary.json` without that key comes from an older X0 run. The run then stops with exit
    code 2.
  - Coverage lists these videos separately as "duplicate content excluded". They are not counted
    as "no cache".
- **Train/test split**: the `split` column of X0 `manifest.csv`. X0 splits by subject (seed 609,
  30 % test), so all of one person's videos are on one side. A subject on both sides stops the
  run with exit code 2.
- **Exercises**: `bicep_curl` and `squat` have rules and are run. Shoulder press and row are TBD
  until D12b and D12c add their rules. Then set `PLUGIN` in `run.py` to their folder names and
  rerun; only the `calibrated` fields of their `calibration.json` are replaced.

### How a video is judged bad

1. Replay the mid-term rep counter on the cached poses, frame by frame:
   `frame_features` → `counter_feature` → `RepCounter("hysteresis")`. This is the same chain as
   `pipeline.analyze_video`; only the poses come from the cache.
2. Give each rep a camera view with `classify_view`, the same way the product does. It uses the
   view thresholds of the pose backend that made the cache (`view_thresholds`, as in
   `pipeline.analyze_video` since ROY-674). An unknown backend stops the run with exit code 2.
   A rule whose `required_view` does not include that view is not checked on that rep.
3. Use counted reps only. Reps the counter rejects (`partial_range`, `too_fast`, and so on) are not
   form errors.
4. A rep is a problem rep when any rule fires on it. Firing follows `rep_table.check_triggered`,
   including "or" conditions.
5. **A video is bad** when at least one rep is counted and **at least half** of the counted reps
   are problem reps. The one-half share was fixed before any data was seen and is not calibrated.
6. A video with no counted rep is judged good, because no rule says it is bad. These videos are
   listed in their own column.
7. "All-bad F1" is the F1 you get by calling every video bad. It is the baseline (see Question).

### Calibration (train subjects only)

- **What is tuned**: each rule's `value`, plus the `value` of each "or" condition. Today only
  `trunk_swing` in `bicep_curl` has an "or" condition. No rule is added, and no comparison
  direction changes.
- **Candidates**: the 0th, 5th, …, 100th percentiles of that feature over counted train reps,
  plus the original value.
- **Objective**: video-level F1 on train subjects. All views are pooled, and each rule gets one
  threshold.
- **Search**:
  - Change one threshold at a time and keep the candidate with the best F1.
  - On a tie, keep the candidate closest to the original value; if still tied, the smaller one.
  - Go through the rules in order, at most 3 passes, and stop early when nothing changes.
  - There is no randomness, so reruns give the same result.
- **Not calibrated**: in these cases the original value and status stay, and the reason is written
  to `calibration.json`:
  - train has only one label;
  - fewer than 10 train reps have the feature;
  - after the search, train F1 is the same for every candidate, so the data says nothing about
    this threshold and the original value cannot be called calibrated.
- **No test data in calibration**: test subjects never reach calibration.
  `test_test_split_does_not_change_calibration` changes only test data and checks that
  `calibration.json` stays byte-identical.

### `calibration.json`

PM agreed this format for Boss on 2026-12-11, in ROY-612. D12a, D12b and D12c use it too. It is
checked with the same conditions as `_check_calibration` in PR #31.

```json
{"exercise": "<plugin folder>", "rules_version": "...", "rules": [
  {"rule_id": "...", "proposed_value": 10, "calibrated": null, "not_calibrated_reason": "..."},
  {"rule_id": "...", "proposed_value": 10, "calibrated": {
      "value": 12.5, "value_status": "calibrated", "n_train_reps": 300, "method": "...",
      "or": [{"feature": "...", "op": ">", "proposed_value": 0.1, "value": 0.2,
              "value_status": "calibrated", "n_train_reps": 300}]}}]}
```

- Records are in the same order as `form_checks`.
- `calibrated` is either `null` with a reason next to it, or an object with a numeric `value`.
  Inside the object, each part (the main condition and each "or" condition) keeps its own
  `value_status`.
- **`rules.json` is never changed**, and the product does not read `calibration.json` yet. PM
  decided this for Boss on 2026-12-11, in ROY-610. Switching the analysis to the calibrated
  values needs its own ticket.
- **Existing files**: if a D12 ticket already made the file, `run.py` first checks `exercise`,
  `rules_version`, the `rule_id` order and every `proposed_value` against `rules.json`.
  - On any mismatch it stops with exit code 2 and writes nothing.
  - Otherwise it replaces only `calibrated` and keeps every other key.
- **Every run writes the file**, including `null` entries, so old values never linger.

## Numbers

<!-- X2:BEGIN generated by run.py; do not edit by hand -->

Not run yet. This needs ROY-609 merged and a machine that has the X0 cache.

<!-- X2:END -->

Raw files:

- `results.json`: every number above, plus coverage for train and test. `x2: digest=` is its
  sha256.
- `src/groundedcoach/exercises/<plugin>/calibration.json`: the calibrated thresholds.

Not measured (TBD):

- per-rep accuracy, because the dataset has no per-rep labels;
- shoulder press and row, until D12b and D12c;
- any cell with fewer than 5 good or 5 bad test videos.

Same numbers on a rerun: TBD for the real data (paste both `x2: digest=` lines here). Offline,
`test_rerun_is_identical` already checks that two runs on the same input give byte-identical
`results.json`, `RESULT.md` and `calibration.json`.

## Conclusion

Real-data answer (rule F1 against the KPI and the all-bad baseline): **TBD**.

### Why "trunk swing" fired on every rep on 12/10

**Cause 1: the "or" condition fired, not the angle.** In `bicep_curl/rules.json`, `trunk_swing`
fires when either of these holds:

- main condition: `trunk_swing_deg > 10`, the range of the trunk angle within the rep;
- "or" condition: `shoulder_shift_norm > 0.10`, the horizontal movement of the shoulder midpoint.

`check_triggered` in `counting/rep_table.py` checks the `or` list when the main condition fails.
On 12/10, rep 1 had a trunk angle range of 7.2°, below 10°. But `shoulder_shift_norm` was 0.12,
above 0.10, so the rule fired (`tests/fixtures/verifier/real_1210/`). The flag itself follows
the rule. The wording was wrong: the coach quoted "7.2°" as evidence, while the shoulder shift
was what fired. ROY-644 (the C7 threshold check) now blocks that sentence.

**Cause 2: `shoulder_shift_norm` passes 0.10 even when the body does not move.** For each frame,
`exercises/bicep_curl/features.py` divides the shoulder midpoint's x by the torso length. The
feature is that ratio's maximum minus its minimum within the rep. Offline tests reproduce two
problems on a synthetic pose that stays completely still:

| Case (body completely still) | `trunk_swing_deg` | `shoulder_shift_norm` | Fires? |
|---|---:|---:|---|
| every joint clearly visible | 0.0 | 0.000 | no |
| far shoulder confidence goes above and below 0.3 | 2.9 | 0.247 | yes, through the "or" condition |
| hip position jitters ±4 %, so the torso length changes | 0.0 | 0.195 | yes, through the "or" condition |

1. **The shoulder keeps disappearing and coming back.**
   - `FrameHelpers.point` uses the midpoint when both shoulders are visible, and the single
     shoulder when only one is.
   - In a three-quarter view the two shoulders are about half a torso length apart, so the
     "midpoint" jumps by about a quarter of a torso length.
   - Side and three-quarter views hide the far shoulder most often, and those are exactly the
     only views where `trunk_swing` is checked.
2. **It divides a position, not a displacement, by the torso length.**
   - The feature measures how "shoulder x ÷ torso length" changes, so any wobble in torso length
     changes it.
   - The change is roughly (shoulder x ÷ torso length) × (relative change in torso length). The
     further right the person stands in the frame, the more sensitive the feature becomes.
   - Pose models are known to jitter at the hips.

Tests: `test_trunk_swing_or_fires_on_still_body_*` in `test_run.py`.

**Evidence on the dataset**: the `trunk_swing` breakdown table in Numbers fills in on the real
run. It shows, for good and bad videos separately:

- how many reps fire through the "or" condition alone;
- how many of those reps had the shoulder visibility toggling;
- how many would not pass 0.10 if the shift were measured in pixels and divided by the median
  torso length.

The 12/10 video is not on the dev machine, so its individual frames were not checked. This
section gives the mechanism, and the dataset table gives how often it happens.

**This ticket changes no rule.** Directions for later tickets:

- record which condition actually fired on each rep (D2d, see the ROY-644 README);
- measure the shift as a pixel displacement divided by the torso length;
- always build the shoulder point from the same side.

### Limits

- Labels are per video. A bad video may contain good reps and the other way round, so the
  one-half rule is a proxy.
- One threshold per rule for all views. Per-view thresholds are not part of the rule format.
- Shoulder press and row are not covered yet.
- The offline tests live in `experiments/`. `pytest`'s `testpaths` is `tests`, so the CI run
  of `scripts/verify` does not include them. Run them with the command in Setup.

### Next

1. After ROY-609 merges, run the command in Setup twice on the X0 output. Commit `results.json`,
   the generated Numbers block and the `calibration.json` files, and fill in Setup's machine,
   date and commit. Check that "no cache" is 0 on the real X0 output.
2. Rerun with shoulder press and row after D12b and D12c.
3. Once ROY-684 (the frame-by-frame core) merges, replay through that core so X2 cannot drift
   away from the product.
