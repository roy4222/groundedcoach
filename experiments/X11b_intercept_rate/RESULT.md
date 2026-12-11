# X11b_intercept_rate: how many wrong System 1 sentences the verifier blocks, and how many right ones it blocks by mistake

> Status: **tool ready, numbers TBD.** The real run needs the full pipeline (real pose model, real decision model, real language model), which only the Mac mini has, and two people labelling the sentences. How to run it: [README.md](README.md) (Traditional Chinese).

## Question

Of the sentences the midterm System 1 coach (no verifier) writes about a set, how many that are actually wrong does the verifier block (intercept rate), and how many that are actually right does it block (false-block rate)? Broken down by error type and by the check that blocked them, next to the same sessions' System 2 reports (verified / rewritten / undecidable, grounding rate).

Why both rates: System 1 sentences carry no evidence, so the evidence check blocks nearly every form or tempo sentence. Counting every block as a success would give a meaningless 100%. A sentence only counts as intercepted if people labelled it wrong. Feeds the KPI "verifier intercept rate" (ROY-598 §2), which is TBD today.

## Setup

| Item | Value |
|---|---|
| machine | TBD (Mac mini; the run writes `machine` into `raw/<run>/meta.json`) |
| network | TBD |
| versions | TBD (pose model, decision model id and provider, language model id and provider: from `raw/<run>/llm_calls.jsonl`, `judge_calls.jsonl` and the reports) |
| date | TBD |
| commit | TBD (collection commit in `meta.json`; table commit printed in the generated block) |

Commands (from the repo root):

```bash
# 1) Mac mini, service running with real models: every video once, with compare (System 1 added)
uv run python experiments/X11b_intercept_rate/run.py --api <service URL> \
  --samples experiments/X11b_intercept_rate/samples_midterm_cc.csv --machine "Mac mini M4"
# 2) two annotators fill raw/<run>/to_label.csv on their own; rows go into eval/labels/system1_claims.csv
# 3) recompute both tables from the cache (no API, no model calls)
uv run python experiments/X11b_intercept_rate/run.py --from-cache
uv run pytest tests/eval/test_claim_split.py -q
```

Inputs:

- Videos: the 9 midterm CC BY clips (5 bicep curl, 4 squat) in [`samples_midterm_cc.csv`](samples_midterm_cc.csv); sources, authors and licenses in `docs/standards/SOURCES.md` (YouTube CC BY 3.0). Files stay on the Mac mini data disk, not in the repo. Boss's own clip is added only if the file exists (`category=boss`); its outputs go to `raw/<run>/private/` (git-ignored) and are not in the public tables.
- Each video runs once through the public API with `compare=true` (contract C1: `POST /api/jobs`, then `GET /api/sessions/{id}` and `/report`). The report's `system1.text` is the System 1 original text; `claims` are the System 2 sentences.
- Midterm verification log (18 sentences, 13 confirmed wrong): old output from 2026-10-30 that cannot be rerun; not included yet. TBD whether to add it as a separate, clearly marked batch once it is in `docs/verification/midterm/`.
- Labels: `eval/labels/system1_claims.csv`, one row per sentence per annotator (`sentence_id, session_id, sentence, is_wrong, error_type, annotator`). Labels of Boss's sentences go to `raw/<run>/private/system1_claims.csv` (same columns, not in the repo). Two annotators label independently from `label_sheet.md` (session data only, no verdicts). Error types are the five codes in `src/groundedcoach/schema/vlog.py` (`ERROR_TYPES`).

Method:

- System 1 text → sentences with `groundedcoach.eval.claim_split.split` (fixed rules, no language model; the rules and the keyword tables are printed at the end of the generated block). Each sentence becomes a claim with its keyword type, no rule_id and no evidence, and goes through `verify_claim` (checks C1–C8; C8, the rule-vs-decision-model cross-check, only applies to sentences with a rule_id and evidence, so it does not fire on System 1 sentences). Blocked = verdict is not `supported`; the blocking check is the first check that is not `supported`.
- Gold label: only sentences that **both** annotators label, and label the same way, are in the main numbers (PM decision on Linear, 2026-12-11). Sentences they disagree on are listed with the verdict; each annotator's own rates are shown too. Sentences with one annotator are not in the main numbers.
- Grounding rate (Table 2) uses the D6b3 definition (PM 2026-12-11): `to_fix` and `did_well` sentences of type form or tempo that carry a rule_id or a model probability and non-empty evidence; computed by the same code as the outbound gate (`src/groundedcoach/verifier/grounding.py`). The verify step fails a job whose grounding is below 100% (`grounding_below_100`), so Table 2 also counts failed jobs and how many of them that gate stopped (from `failures.jsonl`, which keeps the job's and the failed step's error codes).
- Sessions that used a stub, a fake language model or a fake decision model are left out (`collect.fake_reasons`).
- Reports where the language model failed and the built-in fallback message was used (`meta.llm_fallback`) are counted in Table 2 but their sentences are not.

## Numbers

<!-- X11b:BEGIN run.py 產生，不要手改 -->
TBD — not run yet. Needs the Mac mini run (real models) and two annotators' labels.
<!-- X11b:END -->

Boss's own clip (private; numbers only, sentences and labels stay in `raw/<run>/private/`):

<!-- X11b-BOSS:BEGIN run.py 有私有資料時才更新 -->
TBD — only if Boss's clip is run.
<!-- X11b-BOSS:END -->

Raw files (per run, `raw/<run>/`): `meta.json`, `samples.csv`, `sessions/<session_id>/{sample,job,session,report}.json` (each session's raw output), `llm_calls.jsonl` and `judge_calls.jsonl` (calls of these sessions), `failures.jsonl`, `sentences.csv` (every sentence: type, numbers, verdict, check, labels), `to_label.csv`, `label_sheet.md`, `spotcheck.md` (10 sentences for the reviewer), `results.json`.

Reviewer spot check (10 sentences, labels and verdicts): TBD.

## Conclusion

TBD — no real numbers yet.

Limits known in advance:

- One type per sentence, by keyword. A sentence that both counts and praises is typed by the first rule that matches (praise words come first, so "6 reps with perfect form" is checked by the praise check, not the count check). The type decides which checks run, so it moves the rates; the rules are printed with the tables.
- System 1 sentences have no evidence, so every form and tempo sentence is blocked by the evidence check. The table shows how many blocks are "only missing evidence" (`evidence_unsupported`) on both the wrong and the right side.
- Per-rep correctness of the motion itself is not measured here (no per-rep labels); this is about whether sentences are right.
