# Demo checklist (12/18)

Commands to run before the demo, in order, from the repository root on the demo machine (Mac mini).
Each step lists the exit code that means "go". Stop at the first red step and fix it before going on.
Source: ROY-681 (D1i).

## 0. Environment

| Variable | What it points to | Required |
|---|---|---|
| `GC_ENV_FILE` | Env file with the model key. Scripts load it; never print or copy it. | yes |
| `GC_VIDEO_DIR` | Folder with the midterm CC BY clips (`docs/standards/SOURCES.md`). Not in the repo. | yes |
| `GC_FIXED_CLIP` | The private close-up curl clip (expected 6 reps). Not in the repo, path only in the environment. | optional |
| `GC_SCAN_DENYLIST` | Private denylist for the public scan. Never read, print or commit it. | yes, before any push |

Model spending cap for this ticket: 10 USD in total (step 1 is expected under 0.1 USD, step 2 under 0.5 USD).

Demo clips (confirmed by the PM for Boss on 2026-12-11): the three CC BY clips in
`experiments/D1i_e2e_real/videos.txt`, two David Kimmerle clips (dumbbell and hammer curl, 3/4 side)
and one Amanda King clip (alternating curl, front). They are CC BY, so the report and the slides must
credit each clip with the author, the link and the license (`docs/standards/SOURCES.md`). Clips
with injected text (case S1) must also say that text was added. `result_rows.md` and every case file
print this credit line; copy it, do not retype it.

## 1. Tests and lint

```bash
scripts/verify
uv run pytest -q experiments/D1i_e2e_real
```

Go: both exit 0.

## 2. Whole path, every part real

```bash
scripts/e2e_slice.sh --require-real
```

Go: exit 0 and the last lines say `PASS  --require-real: every component called this run is real`
and `e2e: PASS`. A `FAKE ...` line means a stub, a fake pose model, FakeClient or a fake judge was
used; that is not a pass.

## 3. Three CC BY clips through the API

```bash
scripts/e2e_real.sh --broken --out experiments/D1i_e2e_real/raw/$(date +%Y-%m-%d)
```

Go: exit 0 and the last line is `e2e_real: PASS`. For each clip it prints one `PASS`/`FAIL` line per
check (contract, source, reps_vs_analyze, grounding, model_basis, sections, rep_checks, real_parts),
the step timings and every LLM call (role, model, provider, fallback). With `--broken` it also runs:

- `broken_judge`: a decision model id that does not exist. The report still comes out; the checklist
  rows have no usable model answer and show a reason.
- `broken_no_llm_key`: the API starts without the model key. The report uses the built-in sentences
  and `meta.llm_fallback` is `true`.
- `broken_no_person`: a clip with no person. 0 reps and the report says why; never a 500.

If `GC_FIXED_CLIP` is set and the file exists, the fixed clip runs once more (expected 6 reps, framing
hint recorded). Otherwise the output says `SKIPPED: fixed clip not found`.

Copy `result_rows.md` from the run folder into `experiments/D1i_e2e_real/RESULT.md` and fill Setup.

To cross-check one clip by hand:

```bash
GC_POSE_BACKEND=mediapipe uv run gc analyze "$GC_VIDEO_DIR/<clip>" --exercise bicep_curl --json
```

## 4. Verification cases (before vs after)

```bash
uv run python scripts/flaw_run.py --list
uv run python scripts/flaw_run.py --all --fake
uv run python scripts/flaw_run.py --all --repeat 3
```

Go: `--list` prints the case table; `--all --fake` exits 0 without a key (flow only; its case files
stay under `runs/` and are not evidence); `--all --repeat 3` exits 0 and prints
`counted cases` with at least 3. A case counts only when a real run reproduced it in at least 2 of 3
runs. Case files go to `docs/verification/cases/<case>.md` with raw outputs in
`docs/verification/cases/<case>/run<N>/`. The writer refuses any field with an absolute host path or a
key pattern and names the field.

The injection case (S1) draws text on a CC BY clip with `scripts/make_injection_video.py` and compares
the decision model answers with and without it. If the answers do not change, the case file says so;
it then does not count as a blocked case.

## 5. Public scan

```bash
GC_SCAN_DENYLIST="$GC_SCAN_DENYLIST" scripts/scan_public.sh --path docs/verification
GC_SCAN_DENYLIST="$GC_SCAN_DENYLIST" scripts/scan_public.sh
```

Go: both exit 0 (0 hits) before anything is pushed.

## Not evidence

- Runs with the fake pose model, FakeClient, a fake judge, or `--allow-fake` / `--fake`.
- `--require-real` red but reported as passing.
- Only one clip; reps not compared with `gc analyze`.
- Development-machine timings presented as Raspberry Pi timings.
- A case run once, a case reproduced fewer than 2 of 3 times, or a hand-edited "before" text.
- Midterm outputs presented as results of the new flow.
