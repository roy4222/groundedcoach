# D1i_e2e_real: the demo path end to end with real clips and real models

> Status: **driver ready, real run TBD.** The run needs the CC BY clips, the pose model files and the
> model key, so it happens on the Mac mini after the prerequisite tickets merge (ROY-681).
> Nothing below is measured yet; every number is `TBD`. A `--allow-fake` (MOCK) run is not evidence.

## Question

Does the 12/18 demo path work when every part is real: real clip → real pose model → real decision
models → real LLM report → Verifier? For each clip: does the report pass the contract, match
`gc analyze` on reps, have 100% grounding, at least one sentence backed by a model probability, all
four sections with a rest time, and one checklist per counted rep? How long does each step take
(on the dev machine, not the Pi), and what do the model calls cost?

## Setup

| Item | Value |
|---|---|
| machine | TBD (Mac mini; development machine, not the Raspberry Pi) |
| network | TBD |
| versions | TBD (OS, Python, pose backend, decision models, LLM model ids) |
| date | TBD |
| commit | TBD |

Commands, run from the repository root:

```bash
scripts/e2e_slice.sh --require-real
scripts/e2e_real.sh --broken --out experiments/D1i_e2e_real/raw/<date>
GC_POSE_BACKEND=mediapipe uv run gc analyze "$GC_VIDEO_DIR/<clip>" --exercise bicep_curl --json
```

Inputs: three midterm CC BY bicep-curl clips listed in `videos.txt`, read from `GC_VIDEO_DIR`
(confirmed by the PM for Boss on 2026-12-11). They are YouTube CC BY clips, so the report and the
slides must credit them with the author, the link and the license:

| Clip | View | Author (channel) | Source | License |
|---|---|---|---|---|
| Bicep Curl Dumbbell | 3/4 side | David Kimmerle | https://www.youtube.com/watch?v=P8MNX2ocp2U | CC BY (YouTube Creative Commons Attribution) |
| Bicep Hammer Curl | 3/4 side | David Kimmerle | https://www.youtube.com/watch?v=tAQBdzlCMyU | CC BY (YouTube Creative Commons Attribution) |
| HOW TO DO: Alternating Dumbbell Bicep Curls | front | Amanda King | https://www.youtube.com/watch?v=owqeyGCYUlE | CC BY (YouTube Creative Commons Attribution) |

Channel links and download notes are in `docs/standards/SOURCES.md`. Optional fixed clip through `GC_FIXED_CLIP`
(private, never committed; expected 6 reps). The broken inputs: a decision model id that does not
exist, no LLM key, and a clip without a person. Videos and model files are not in the repo.

Keyframes are sent to the cloud decision models (this differs from the midterm "video stays on the
device" claim); the number sent per clip is recorded below.

## Numbers

Per clip (paste `result_rows.md` from the run folder; step names exactly as in the job):

| Run | Video | Steps (ms, as in the job) | Total ms | Wall ms | Reps (report / gc analyze) | Judge calls / USD | LLM calls / USD | Keyframes sent | Checks |
|---|---|---|---|---|---|---|---|---|---|
| video1 | TBD | TBD | TBD | TBD | TBD / TBD | TBD / TBD | TBD / TBD | TBD | TBD |
| video2 | TBD | TBD | TBD | TBD | TBD / TBD | TBD / TBD | TBD / TBD | TBD | TBD |
| video3 | TBD | TBD | TBD | TBD | TBD / TBD | TBD / TBD | TBD / TBD | TBD | TBD |
| broken_no_person | TBD | TBD | TBD | TBD | TBD / - | TBD / TBD | TBD / TBD | TBD | TBD |
| broken_judge | TBD | TBD | TBD | TBD | TBD / - | TBD / TBD | TBD / TBD | TBD | TBD |
| broken_no_llm_key | TBD | TBD | TBD | TBD | TBD / - | TBD / TBD | TBD / TBD | TBD | TBD |
| fixed_clip | GC_FIXED_CLIP | TBD | TBD | TBD | TBD / TBD (expected 6) | TBD / TBD | TBD / TBD | TBD | TBD |

| Item | Value |
|---|---|
| `scripts/e2e_slice.sh --require-real` exit code | TBD |
| `scripts/e2e_real.sh` exit code | TBD |
| Total model cost (USD) | TBD |
| LLM rows (primary or fallback, provider) | TBD (see `raw/<date>/video*/llm_calls.jsonl`) |
| Reviewer rerun of one clip | TBD |

Raw files: `raw/<date>/` (per clip: `job.json`, `events.json`, `report.json`, `llm_calls.jsonl`,
`judge_calls.jsonl`; plus `summary.json` and `result_rows.md`).

## Conclusion

TBD after the real run. Limits known in advance: the timings are from the development machine, not
the Pi (the Pi budget is X4d/X7b); three clips is a smoke test, not an accuracy measurement (X11b).
