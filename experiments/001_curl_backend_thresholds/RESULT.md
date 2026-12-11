# 001_curl_backend_thresholds: per-backend thresholds for the curl rules trunk_swing and elbow_flare

> Linear ROY-714 (follow-up of ROY-670 / D2b). The ticket has no experiment ID, so this folder uses a serial number.
> The **Protocol** below was written on 2026-12-11, before any labels were collected. It follows the PM decisions
> recorded on ROY-714 (comments 3cfac49a, c8e55c71, c5eb5220 and their replies). Change it only with a PM decision.

## Question

ROY-670 table 2 found the lowest curl agreement between MediaPipe and MoveNet on two rules:
trunk_swing 80 % and elbow_flare 82 %. The pass mark was 90 %.
Can each pose backend get its own thresholds for these two rules, so that each backend matches
human-labelled ground truth? Report the agreement rate and the hits against ground truth, before and after.

Agreement alone is not the goal: two backends that never fire also agree 100 %.

## Setup

| Item | Value |
|---|---|
| machine | TBD (Mac mini; the videos and models are only there) |
| network | n/a |
| versions | TBD (OS, Python, mediapipe, onnxruntime, pose models) |
| date | TBD |
| commit | TBD |

Inputs: the 9 midterm CC BY clips used by ROY-670 (list in `docs/standards/SOURCES.md`; not in the repo).
Pose backends: MediaPipe full (default) and MoveNet Thunder. `conf_min` stays 0.3 for MediaPipe (ROY-670).
Changing `conf_min` is out of scope for this page unless the PM approves it; it would also need all three ROY-670 tables re-run.

Command(s), copied exactly when run:

```bash
TBD
```

### Protocol (pre-registered)

**Ground truth (PM, 2026-12-11).**

1. trunk_swing: the 8 reps of `bicep_curl_34side_dumbbell_kimmerle` named in ROY-670. A person watches each rep and records
   whether the body swings (`yes` / `no` / `unclear`).
2. elbow_flare: the same 8 reps, watched rep by rep: do the elbows flare out?
   - This clip is 3/4 view (ROY-670: view=34). elbow_flare is judged only in front view (`required_view: ["front"]`), so neither backend judges these reps.
   - Record the labels anyway. List them as **not applicable**; they are not in any denominator.
   - The only exception is a rep that a backend classified as `front`.
3. Both rules: every rep, on all 9 clips, where the two backends disagree on the flag. A person watches it and labels it the same way. These reps join the ground truth.
4. `unclear` labels are listed but left out of the denominators.

**Labels file.** `labels.csv` in this folder, one row per (rep, rule):
`video, t_start_s, t_end_s, rule, truth, view_seen, note`. `truth` is `yes|no|unclear`.
Reps are matched to each backend's reps by time overlap, the same way as ROY-670 table 2.
No hostnames, user names or video files.

**Per-rep features to record** (both backends, every rep, with its `view`):
`trunk_swing_deg`, `shoulder_shift_norm`, `elbow_hip_dx_norm_max`. All three come from `counting.rep_table.rep_features`.

**Choosing thresholds.**

1. "Before" = the `rules.json` values for both backends: trunk_swing `trunk_swing_deg > 10` or `shoulder_shift_norm > 0.10`; elbow_flare `elbow_hip_dx_norm_max > 0.35`.
2. For each backend and rule, choose the threshold that gives the most hits against ground truth on the labelled reps where that backend judged the rule.
   - Candidate values are the midpoints between neighbouring observed feature values.
   - On a tie, keep the value closest to the `rules.json` value.
   - trunk_swing has two thresholds (main and `or`): search both.
3. Write the chosen values only into `src/groundedcoach/exercises/bicep_curl/calibration.json` under `by_backend`. `rules.json` is never changed (PM 12/11).
4. `value_status: calibrated` (with `evidence` = this page, commit, date, and `n` = the denominator) only when that rule's denominator for that backend is at least 20.
   Below that, a changed value stays `proposed`. This page then says "insufficient sample" and draws no conclusion.
   PM confirmed this on 2026-12-11 (ROY-714 comment 15b9a351). `counting/calibration.py` rejects `calibrated` with `n` < 20.

**Re-running ROY-670 table 2.**

- Agreement counts aligned reps where both backends judged the rule.
- Flags in cached sessions (`--from-cache`) were computed with the old thresholds. Either re-judge from the cached per-rep features, or re-run without the cache.
- Every cell states its denominator.

## Numbers

Agreement between backends (aligned reps, ROY-670 table 2 method):

| Rule | Before: agree / aligned | Before (%) | After: agree / aligned | After (%) | Notes |
|---|---|---|---|---|---|
| trunk_swing | TBD | 80 (ROY-670) | TBD | TBD | TBD |
| elbow_flare | TBD | 82 (ROY-670) | TBD | TBD | TBD |

Hits against ground truth (labelled reps the backend judged; `unclear` and not-applicable excluded):

| Rule | Backend | Before: hits / n | After: hits / n | Threshold before | Threshold after | value_status | Notes |
|---|---|---|---|---|---|---|---|
| trunk_swing | MediaPipe full | TBD | TBD | 10 / 0.10 | TBD | TBD | TBD |
| trunk_swing | MoveNet Thunder | TBD | TBD | 10 / 0.10 | TBD | TBD | TBD |
| elbow_flare | MediaPipe full | TBD | TBD | 0.35 | TBD | TBD | TBD |
| elbow_flare | MoveNet Thunder | TBD | TBD | 0.35 | TBD | TBD | TBD |

elbow_flare labels on the 8 kimmerle reps (not applicable, 3/4 view): TBD.

Raw files: `labels.csv`, per-rep feature CSVs per backend — TBD.

## Conclusion

TBD. If a denominator is below 20, write "insufficient sample" for that rule and backend, and do not draw a conclusion.
