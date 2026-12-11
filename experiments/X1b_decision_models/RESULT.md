# X1b_decision_models: three decision models on the same videos — which is accurate, fast and cheap enough to be primary (ROY-611)

> **Status: code, method and offline tests are done; the real run has not happened yet.**
> It needs the X0 outputs (manifest, reps, pose cache) and the X2 results on the machine that
> holds them, plus the OpenRouter key. The generated block below says TBD until then. TBD means
> "not measured", not zero.
>
> **Caveat: X0's per-rep cut is not accurate yet** (「X0 切每一下抽查 18%，數字僅供流程驗證」).
> X0's 50-rep spot check, judged by Claude, found 18 % correct (bicep curl 27.6 %, squat 4.8 %;
> target ≥ 90 %). Every X1b number depends on that cut, because the keyframes come from each rep.
> Until the cut is fixed, any number here is for checking the pipeline only, and no conclusion is
> drawn from it. `run.py` reads X0's `spotcheck/review.csv` and marks its own output provisional
> while the accuracy is below 90 % (or unknown).
>
> How to rerun: [README.md](README.md) (Traditional Chinese). Format: `experiments/_template/RESULT.md`.

## Question

On the same Mendeley videos, how do the three candidate decision models compare when they judge
form from 1, 2 or 3 keyframes per rep?

- Accuracy: video-level precision / recall / F1 (positive class = **bad** form), test subjects only.
  Same aggregation as X2, so the two can sit side by side.
- Speed: latency per call, median and P90.
- Cost: USD per 30-rep session.
- Not judgeable: share of reps the model could not judge, and share of fault questions left at `cannot_tell`.
- Decision fed: which model is primary and which is the fallback (`GC_JUDGE_OPENROUTER_MODEL`,
  `GC_JUDGE_OPENROUTER_FALLBACK`), the calibrated `GC_JUDGE_YES_MIN` / `GC_JUDGE_NO_MAX`
  (now the uncalibrated 0.7 / 0.3 in `src/groundedcoach/judge/settings.py`), and the fewest
  keyframes per rep that are enough.

**Scope: bicep curl only.** Only bicep curl calibrates the thresholds and decides the primary and
the fallback (PM for Boss, 2026-12-11, on ROY-611). The other exercises cannot be scored yet:
squat has no question bank, row has no exercise plugin, and X0 does not cut shoulder reps because
its `shoulder` folder does not map to the `shoulder_press` plugin. A shoulder-press row is added
once X0 maps them; it is listed for reference and does not change the choice.

Candidates (OpenRouter Decisions API, D3b adapter): `google/gemini-decision-1` (gemini),
`typesafe/jev-1.14` (jev), `cloudflare/clef-flash` (clef, always pinned to the Cloudflare provider;
unpinned Clef numbers are not evidence and the script refuses to run without the pin).

## Setup

| Item | Value |
|---|---|
| machine | Real run: TBD (the machine with the X0 outputs and the API key). Code and offline tests: a Linux dev machine (Linux 6.17, x86_64), no API key, no bicep-curl videos. |
| network | Real run: TBD. Offline tests: n/a (fake HTTP transport). |
| versions | Python 3.13.15 (uv), numpy 2.5.4, httpx 0.28.1, opencv 5.0.0. Question banks: `bicep_curl` questions_version 1.0.0, `shoulder_press` 0.1.0. Pose backend comes from X0 `summary.json`. Model versions as returned are recorded per call in `raw/calls.csv` (`provider`) and in the response cache. |
| date | Real run: TBD. Code and offline tests: 2026-12-11. |
| commit | Real run: TBD (each run appends its commit to `raw/runs.jsonl`). |

Commands, from the repo root:

```bash
# what it would cost (no API calls)
uv run python experiments/X1b_decision_models/run.py --dry-run --x0 <X0 out> --root <dataset>

# the real run (acceptance command; the spending cap is a hard stop)
uv run python experiments/X1b_decision_models/run.py --budget-usd 3 --x0 <X0 out> --root <dataset>

# run it again: every response comes from the cache, `live=0`, and `x1b: digest=` is the same
# (failed calls are not cached and are retried, so the first rerun after failures can differ)
uv run python experiments/X1b_decision_models/run.py --budget-usd 3 --x0 <X0 out> --root <dataset>

# offline tests (fake HTTP, synthetic videos, no dataset or key needed)
uv run pytest -q experiments/X1b_decision_models/test_run.py
```

Inputs:

- Videos: Mendeley "Dataset Exercise Quality-wise" (CC BY 4.0, DOI `10.17632/kgbb3yn47p.3`,
  <https://data.mendeley.com/datasets/kgbb3yn47p/3>). Not in the repo.
- X0 (ROY-609) outputs: `manifest.csv` (subject, quality, view, train/test split by subject),
  `summary.json` (`duplicate_content`: the 19 groups / 39 videos with identical content and
  conflicting labels are excluded, as in X2), `reps.csv` (only counted reps), pose cache.
- Question banks: `src/groundedcoach/exercises/<plugin>/questions.json` (X5). Exercises without
  a bank or without rule-mapped choice questions are TBD (squat has no bank yet; row has no plugin).
- X2 (ROY-610) `experiments/X2_rule_baseline/results.json` for the rules-only row.

Method:

1. **Sampling.** Every usable video of both splits; per video, `--reps-per-video` counted reps
   (default 3) drawn with a per-video seeded RNG (seed 611). Train videos calibrate thresholds;
   numbers are reported on test videos only.
2. **Keyframes** follow D2a3 (ROY-656) roles: `bottom` = frame where the counter feature reaches
   its extreme in the rep, `mid` = after bottom, closest to halfway between bottom and top values,
   `top` = end of the rep. With the X0 pose cache the roles come from the counter feature
   (`pick=pose`); without it they fall back to times inside the rep (`pick=time`: 50 %, 75 %,
   100 %). Counts of each are in the Coverage table. 1 frame = bottom, 2 = bottom+mid,
   3 = bottom+mid+top (the D2a3 strategies).
3. **Questions** are what `judge_ask_rep` sends for that camera view: the visibility question
   plus the form questions whose `applicable_views` include the video's view (dataset `diagonal`
   = bank `34`). One call per rep × model × frame count, same context sentence as the product.
4. **Calls** go through the D3b `OpenRouterJudge` with the model named, no fallback, response
   cache on (`<work>/judge_cache`). Before each live call the script checks
   spent + in-flight estimate + this call's estimate ≤ `--budget-usd`; once it would exceed, it
   stops calling the API and only reads the cache. Reps are shuffled once and each rep's 9 calls
   run together, so a stopped run covers every configuration equally. What was not run is counted.
5. **Per-rep verdicts** use the product code (`judge.service._judge`): a form answer counts only
   when its probability ≥ `yes_min` (else `cannot_tell`); visibility "yes" < `visible_min` (0.5)
   makes the rep not judgeable. A rep is **faulty** when any rule-mapped choice question's
   verdict is `large`; `slight` counts as no (C8 `choice_stance`, PM 12/11). Questions without a
   rule (`whole_body_in_frame`, `top_range`) are recorded but do not decide.
6. **Per-video verdict** is the X2 rule: bad when at least 50 % of its judged sampled reps are
   faulty; a video with no judged rep counts as good. Difference from X2: X1b looks at the
   sampled reps, X2 at all counted reps.
7. **Thresholds.** For each model × frame count, `yes_min` is picked from 0.35–0.95 (step 0.05;
   Jev only returns two decimals) to maximise train video-level F1 on bicep curl (the only exercise
   in scope; it needs at least 20 test videos); ties go to the value closest to 0.7. `no_max` only matters for
   yes/no form questions; the current banks have none, so it stays 0.3 and is marked unused.
   If train has fewer than 5 good or 5 bad videos, the defaults stay.
8. **Choice (train only, decided before seeing test).** Per model, the fewest frames whose train
   F1 is within 0.02 of that model's best. Across models, highest train F1; within 0.02 the
   cheaper per session wins, then the lower P90 latency. Fallback = next in that order. A model
   is not eligible when any of its answers came from a provider other than its pin. No
   conclusion for an exercise with fewer than 20 test videos.

## Numbers

Generated by `run.py` between the markers; do not edit by hand. Raw files:

- `results.json`: every number below, plus per-view cells, call-failure reasons, served-by counts.
- `raw/calls.csv`: one row per call (video, rep, model, frames, status, provider, latency, cost,
  each answer's choice and probability). No images, no keys.
- `raw/runs.jsonl`: one line per run (commit, budget, live calls, cache hits, not run, spent).
- Response cache and keyframe JPEGs stay outside the repo (`--work`, default
  `$GC_RUNS_DIR/x1b_decision_models`).

<!-- X1b:BEGIN generated by run.py; do not edit by hand -->

Not run yet: TBD. The real run fills this block.

| Exercise | Model | Frames | Thresholds yes / no (train) | Train F1 | Test P / R / F1 (calibrated) | Test F1 at 0.7 / 0.3 | Median (ms) | P90 (ms) | USD per 30-rep session | Not judgeable (reps) | cannot_tell (fault questions) | Served by |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bicep_curl | gemini / jev / clef | 1 / 2 / 3 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| bicep_curl | X2 rules only | — | TBD | — | TBD | TBD | — | — | 0 | — | — | — |
| bicep_curl | X15 general vision LLM | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |

<!-- X1b:END -->

Proposed defaults are applied by hand after the run (the script never edits source files):

| File | Setting | Before | After |
|---|---|---|---|
| `src/groundedcoach/judge/settings.py` | `GC_JUDGE_YES_MIN` default | 0.7 | TBD |
| `src/groundedcoach/judge/settings.py` | `GC_JUDGE_NO_MAX` default | 0.3 | TBD |
| `src/groundedcoach/judge/providers/openrouter.py` | `OpenRouterSettings.model` | gemini | TBD |
| `src/groundedcoach/judge/providers/openrouter.py` | `OpenRouterSettings.fallback` | jev | TBD |

## Conclusion

TBD until the real run, and no conclusion while the result is provisional (see the caveat at the
top). The Choice subsection of the generated block will name the primary,
the fallback and the fewest keyframes, with the rule that decided it.

Limits known in advance:

- Accuracy is per video, not per rep (the dataset has only whole-video good/bad labels).
- Bicep curl only (see Scope). Shoulder press, squat and row are TBD; the choice may need a second
  look once shoulder press is added.
- Per-call latency includes image preparation and at most one retry, measured from the machine
  that runs it with `--concurrency` requests in flight (default 4).
- The fallback is chosen from accuracy and cost only. A timeout on the primary retries the same
  model before falling back (D3b review note 3), so a slow primary can still use up the 10 s
  budget. Not measured here.
- X15 (a general vision LLM judging directly) was not done: TBD.
