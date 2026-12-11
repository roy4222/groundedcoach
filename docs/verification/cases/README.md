# Verification cases (before vs after)

One file per case, written by `scripts/flaw_run.py` from a real run (ROY-681, D1i step 2).
Format per case, in English: "original defect → checking mechanism → result after the redesign".

| Part of each case file | Where it comes from |
|---|---|
| Before (verbatim) | System 1 text stored in the report (`system1.text`, upload with `compare`), or the Coach draft sentence the Verifier rewrote or removed (`verifier.original_text`), or the per-rep checklist row, or the decision model answers with and without injected text |
| Blocked by | Check name and reason code (`src/groundedcoach/verifier/outcome.py`; the rule x model cross-check is `cross_model`), or `cross_check` for a per-rep checklist row |
| After | The System 2 report sentences with their Verifier status |
| Provenance | session_id, job_id, LLM model and provider per call, decision models, commit, date, machine |
| Rerun | One command, relative to the repository root |
| Reproduced | How many of 3 runs reproduced it; fewer than 2 does not count toward the 3-case minimum |

Raw outputs for each run sit in `<case>/run<N>/`. The writer refuses any field that contains an
absolute host path or a key pattern. Files from `--fake` runs are never written here.

Midterm material (the 10/30 log and LLM outputs) cannot be rerun and is kept apart in
`docs/verification/midterm/` once approved; it is not a result of this flow.
