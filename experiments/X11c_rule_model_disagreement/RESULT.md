# X11c_rule_model_disagreement: how often the rule and the decision model disagree on the same rep, and how much becomes "cannot judge"

> Status: **tool ready, numbers TBD.** The real run needs the full pipeline with the real decision model (Mac mini) and the Mendeley videos on the data disk; X0's list is in the repo (`experiments/X0_mendeley/raw/`). How to run it: [README.md](README.md) (Traditional Chinese).

## Question

For the same rep and the same rule, how often do the rule (flag or no flag) and the decision model (the probability it returns for "yes") give the same answer? When they differ, why? And with the cross-check thresholds at 0.7 / 0.3 (proposed, not calibrated), what share of rows and reps becomes "cannot judge"; how does that change at 0.6 / 0.4 and 0.8 / 0.2?

If disagreement is high, reports fill up with "cannot judge"; if it is near zero, the cross-check adds nothing. This decides whether the thresholds need tuning. Choosing the decision model (ROY-611) and calibrating rule thresholds (ROY-610) are separate tickets.

## Setup

| Item | Value |
|---|---|
| machine | TBD (Mac mini; written into `raw/<run>/meta.json`) |
| network | TBD |
| versions | TBD; decision model id and provider per row in `rows.csv` and the generated block. Primary model: the one ROY-611 picks; until then the 12/10 provisional choice (Gemini Decision 1 primary, Jev fallback). |
| date | TBD |
| commit | TBD (collection commit in `meta.json`; table commit in the generated block) |

Commands (from the repo root):

```bash
# 1) Mac mini, service running with real models (judge cache pointed into raw/, see README)
uv run python experiments/X11c_rule_model_disagreement/run.py --api <service URL> \
  --mendeley-x0 <X0 output folder> --mendeley-root <extracted dataset root> \
  --samples experiments/X11b_intercept_rate/samples_midterm_cc.csv --machine "Mac mini M4"
# 2) recompute all tables from the cache (no API, no model calls)
uv run python experiments/X11c_rule_model_disagreement/run.py --from-cache
```

Inputs (existing data only; no new recordings, no per-rep human labels):

- Mendeley "A Multi-View Raw Video Dataset of Seven Fitness Exercises with Good/Bad Form Labels", v3, CC BY 4.0, DOI [10.17632/kgbb3yn47p.3](https://doi.org/10.17632/kgbb3yn47p.3). Bicep curl and squat only. The list, labels (video-level good / bad) and subject split come from X0's `manifest.csv`; the 19 groups (39 videos) with identical content are left out (`summary.json` `duplicate_content`, PM 2026-12-11), as are videos X0 failed on. The generated block lists how many were left out. With the X0 output now in the repo that leaves 275 videos (bicep curl 68 bad / 68 good, squat 70 bad / 69 good; 25 duplicates left out). Only X0's video list and video-level labels are used: X0's own per-rep split (`reps.csv`, spot check 18% correct, being fixed) is not used here; reps come from the pipeline's own count in each run.
- The 9 midterm CC BY clips (YouTube CC BY 3.0, `docs/standards/SOURCES.md`), no labels.
- Boss's clip only if the file exists; otherwise SKIPPED. Its numbers appear only in the Boss block below; its raw output stays in `raw/<run>/private/` (git-ignored).

Method (all definitions also in `run.py`):

- Rows = the report's per-rep check list (`reps[].checks[]`, contract `CheckRow`): one rep × one rule, with the rule's flag and the model's probability for "yes" (`model.probability`, the option probability the model returned, not a calibrated probability; the `confidence` field is not used).
- Compared row: the rule is measurable (`flagged` not null) and the model gave yes, no or uncertain. The model answer is read by the C8 cross-check itself (`src/groundedcoach/verifier/arbitration.py`): the chosen option's stance from the arbitration table (large → yes; slight, none → no; cannot_tell → cannot see) and that option's probability; yes needs ≥ high, no needs ≥ 1 − low, otherwise uncertain. Agreement = rows with the same answer / compared rows.
- Mendeley video-level P/R/F1, bad = positive: a video counts as flagged if any rep is flagged (rule: `flagged`; model: C8 reads yes). Video-level labels are not per-rep answers; per-rep accuracy is TBD.
- Causes of disagreement (opposite answers or an uncertain model), first that holds: view → keyframe missed → joint out of frame → threshold edge (rule value within 10% of the threshold) → model uncertain → other. These are heuristics from the session data; the 12/10 real case is shown first.
- "Cannot judge" follows C8's arbitration table (`src/groundedcoach/verifier/arbitration_table.json`; opposite answers, uncertain, model cannot see, rule cannot measure → cannot judge; no model result → rule only). The threshold sweep reruns the same C8 code with other thresholds. The generated block reports how many rows match the `outcome` stored in the reports, as a check that the reports and C8 agree. Rep colour follows the PM rule of 2026-12-11 (ROY-690).
- Clef-flash results without a provider lock are left out (the same question jumps between providers): if `judge_calls.jsonl` shows more than one provider for Clef-flash, or there is no call log to check, those rows are excluded and the count is shown.
- Sessions with a stub or a fake decision model are left out.

## Numbers

<!-- X11c:BEGIN run.py 產生，不要手改 -->
TBD — not run yet. Needs the Mac mini run (real decision model) and X0's Mendeley list.
<!-- X11c:END -->

Boss videos:

<!-- X11c-BOSS:BEGIN run.py 有私有資料時才更新 -->
SKIPPED — no file yet.
<!-- X11c-BOSS:END -->

Raw files (per run, `raw/<run>/`): `meta.json`, `samples.csv`, `sessions/<session_id>/{sample,job,session,report}.json`, `judge_calls.jsonl`, `llm_calls.jsonl`, `judge_cache/` (the decision model's raw responses, no images; see README), `failures.jsonl`, `rows.csv` (every row with its arbitration and cause), `results.json`.

Reviewer recomputation (`--from-cache`, same numbers): TBD.

## Conclusion

TBD — no real numbers yet.

Limits known in advance: Mendeley labels are per video, so P/R/F1 says whether a rule or the model flags a bad video at all, not whether it flags the right rep. The cause of a disagreement is assigned by fixed rules from the session data, not by looking at the frames.
