# X5_questions: does the bicep curl question bank get sensible answers from the main decision model?

> How to rerun: [README.md](README.md) (Traditional Chinese). Why each question is worded the way it is: `docs/standards/bicep_curl.md`.

**Status: not run yet.** The question bank (`questions_version` 1.0.0) and `run.py` are in place and tested offline with a fake model.
No real model has been asked, and nobody has reviewed any rep. Nothing below counts as evidence until Numbers is filled from a real run.

## Question

For each bicep curl question in `src/groundedcoach/exercises/bicep_curl/questions.json`, does the main decision model give answers that a person looking at the same 3 keyframes judges reasonable?
Which wordings produce unreasonable or unstable answers, and what did we change?

Pass: at least 20 reps reviewed in one run, one row per rep, with the reviewer named and every question asked at that view marked (reps with a model error do not count); every question's answer distribution reported, with reps the Form Judge would not judge (`not_visible`) in a separate table; every rep marked 不合理 listed with the model's answer.
This feeds the Form Judge (ROY-606/607) and the Verifier cross-check (ROY-683). Out of scope: comparing the three models and calibrating thresholds (X1b), lowering speed (no question; the rule `eccentric_fast` handles it).

## Setup

| Item | Value |
|---|---|
| machine | TBD |
| network | TBD |
| versions | TBD (OS, Python, pose model used by `gc analyze`, model id returned by the provider) |
| date | TBD |
| commit | TBD |
| questions | `bicep_curl` `questions_version` 1.0.0: `whole_body_in_frame`, `arm_visible`, `upper_arm_swing`, `torso_swing`, `top_range`, `elbow_flare` |
| frames per rep | 3 keyframes from ROY-656 (`bottom`, `mid`, `top`), sent in time order |
| reps | 3 per video, spread out, skipping the first and last counted reps when there are enough |
| model | main model, provisionally `google/gemini-decision-1` (ROY-599, 2026-12-10), through the Form Judge provider (ROY-606 interface, ROY-607 OpenRouter) |
| thresholds | Form Judge defaults: chosen option ≥ 0.7 counts, otherwise `cannot_tell`; `arm_visible` yes < 0.5 (`GC_JUDGE_VISIBLE_MIN`) makes the whole rep `not_visible` in the Form Judge. The experiment still keeps every answer for review and records the Form Judge outcome per rep (`formal`). Proposed values, not calibrated |
| reviewer | TBD (name a person; an AI reviewer must be labelled as such) |

Command(s) used, copied exactly:

```bash
TBD
```

Inputs: the 5 CC BY bicep curl videos listed in `docs/standards/SOURCES.md` (thumbnails allowed here, with attribution) and Boss's 2 videos (2026-10-30 self-recorded, 2026-12-10 side close-up; text results only, named `private1`, `private2`). No video is committed.

Not run on 2026-12-11: the machine used for this ticket has no test videos and no OpenRouter key, and ROY-607 and ROY-656 are not merged yet (ROY-606 was merged on 2026-12-11; `run.py` now calls its provider interface directly).

## Numbers

TBD. Paste the tables from `run.py summarize` (`summary-<run>.md`) here:

| Table | Value |
|---|---|
| Answer distribution per question (verdicts, top choice with mean probability, human marks), split into reps the Form Judge judges and reps it stops at the visibility question | TBD |
| Per-rep record (at least 20 rows, with the Form Judge outcome per rep) | TBD |
| Reps marked 不合理, with CC BY thumbnails from `frames/` and attribution | TBD |

Raw files: TBD. `run.py summarize --raw-out experiments/X5_questions/raw` copies each reported run's `answers-<run>.jsonl` (that run's lines only) and filled `review-<run>.csv` into [raw/](raw/); list the file names here. `reps.json`, `sheet-*.html` and `runs/` stay on the machine that ran it.

### Wording changes

Before the first real run, from the ticket draft to 1.0.0 (details and reasons: `docs/standards/bicep_curl.md`, section 措辭怎麼來的):

| Question | Before (ticket draft) | 1.0.0 | Why |
|---|---|---|---|
| `whole_body_in_frame` | yes/no: are the head and feet in the frame | choice `in_frame` / `cut_off` / `cannot_tell` | as a yes/no question with no rule it would count as a visibility question and block every rep of a close-up video (PM agreed for Boss on ROY-608, 2026-12-11) |
| `arm_visible` | are the shoulder, elbow and wrist of the working arm visible | the lifting arm nearest the camera; adds the same-side hip; in every frame | 2026-12-10 close-up video: the three models answered 0.35, 0.34, 0.71; the three rules need the hip |
| `upper_arm_swing` | how far does the upper arm swing forward | does the elbow leave the side of the torso (forward, up or back); `large` = about 35° or more | match the rule: it measures the range of the upper-arm angle in any direction, threshold 35° (Pose Trainer) |
| `torso_swing` | does the body lean back or rock to help | same; `large` = about 10° or more | match the rule's proposed threshold |
| `top_range` | did the curl reach the top | look at the frame where the dumbbell is highest; `full` = under about 70°, `partial` = stays above about 70° | 2026-12-10 close-up video: not top 0.52 vs top 0.66 and 0.93; one boundary so no rep fits neither option |
| `elbow_flare` | does the elbow flare out (front only) | same, options spelled out | — |

After the real run: TBD (before / after text, and the answer distribution of both runs on the same reps).

## Conclusion

TBD. Nothing has been measured yet.
