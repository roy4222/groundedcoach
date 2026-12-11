# X5_questions: does the bicep curl question bank get sensible answers from the main decision model?

> How to rerun: [README.md](README.md) (Traditional Chinese). Why each question is worded the way it is: `docs/standards/bicep_curl.md`.

**Status: not run yet.** The question bank (`questions_version` 1.0.0) and `run.py` are in place and tested offline with a fake model.
No real model has been asked, and nobody has reviewed any rep. Nothing below counts as evidence until the Numbers section is filled from a real run.

## Question

For each bicep curl question in `src/groundedcoach/exercises/bicep_curl/questions.json`, does the main decision model give answers that a person looking at the same 3 keyframes judges reasonable?
Which wordings produce unreasonable or unstable answers, and what did we change?

Pass: at least 20 reps reviewed, one row per rep, with the reviewer named; every question's answer distribution reported; every rep marked 不合理 listed with the model's answer.
Out of scope: comparing the three models and calibrating thresholds (X1b), lowering speed (no question; the rule `eccentric_fast` handles it).

## Setup

| Item | Value |
|---|---|
| questions | `bicep_curl` `questions_version` 1.0.0: `whole_body_in_frame`, `arm_visible`, `upper_arm_swing`, `torso_swing`, `top_range`, `elbow_flare` |
| frames per rep | 3 keyframes from ROY-656 (`bottom`, `mid`, `top`), sent in time order |
| reps | 3 per video, spread out, skipping the first and last counted reps |
| videos | 5 CC BY bicep curl videos from `docs/standards/SOURCES.md` + 2 private videos from Boss (text results only, no frames) |
| model | main model, provisionally `google/gemini-decision-1` (ROY-599, 2026-12-10), through the Form Judge provider (ROY-606 interface, ROY-607 OpenRouter) |
| thresholds | Form Judge defaults: chosen option ≥ 0.7 counts; otherwise `cannot_tell`. Proposed values, not calibrated |
| machine, date, commit | TBD |
| command | TBD (see README.md) |
| reviewer | TBD (name a person; an AI reviewer must be labelled as such) |

Not run on 2026-12-11 because the machine used for this ticket (fenris-isaac) has no test videos and no OpenRouter key, and ROY-606, ROY-607 and ROY-656 were not merged yet.

## Numbers

TBD. Paste the tables from `run.py summarize` (`summary-<run>.md`) here:

1. Answer distribution per question (verdicts, top choice with mean probability, human marks).
2. Per-rep record (at least 20 rows).
3. Reps marked 不合理, with CC BY thumbnails from `frames/` and their attribution; private videos as text only.

## Wording changes

Before the first real run, from the ticket draft to 1.0.0 (details and reasons: `docs/standards/bicep_curl.md`, section 措辭怎麼來的):

| Question | Before (ticket draft) | 1.0.0 | Why |
|---|---|---|---|
| `whole_body_in_frame` | yes/no: are the head and feet in the frame | choice `in_frame` / `cut_off` / `cannot_tell` | as a yes/no question with no rule it would count as a visibility question and block every rep of a close-up video (asked PM on ROY-608) |
| `arm_visible` | are the shoulder, elbow and wrist of the working arm visible | the lifting arm nearest the camera; adds the same-side hip; in every frame | 2026-12-10 close-up video: the three models answered 0.35, 0.34, 0.71; the three rules need the hip |
| `upper_arm_swing` | how far does the upper arm swing forward | does the elbow leave the side of the torso (forward, up or back); `large` = about 35° or more | match the rule: it measures the range of the upper-arm angle in any direction, threshold 35° (Pose Trainer) |
| `torso_swing` | does the body lean back or rock to help | same; `large` = about 10° or more | match the rule's proposed threshold |
| `top_range` | did the curl reach the top | look at the frame where the dumbbell is highest; `full` = under about 70°, `partial` = stays above about 70° | 2026-12-10 close-up video: not top 0.52 vs top 0.66 and 0.93; one boundary so no rep fits neither option |
| `elbow_flare` | does the elbow flare out (front only) | same, options spelled out | — |

After the real run: TBD (before / after text, and the answer distribution of both runs on the same reps).

## Conclusion

TBD.
