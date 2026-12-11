# X7b_upload_budget: per-segment time from upload to report, and the slowest segment

> Status: **tool ready, numbers TBD.** The real measurement runs on the Mac mini through the public URL
> once every station on the upload path is real (see "Blocked on" below). Until then every number on
> this page is `TBD`. The loopback smoke run in the PR used the D1e fixture runner and is **not evidence**.

## Question

How long does a user wait from pressing upload to seeing the report, how is that time split across
the pipeline segments, and which segment is the slowest?
Pass/fail: the user story asks for the report "within one or two minutes" (total p95 ≤ 120 000 ms).
These numbers are the "before" baseline for the 1/7 before-vs-after comparison.

## Setup

| Item | Value |
|---|---|
| machine | Backend: Raspberry Pi 5 (RAM TBD). Client: Mac mini (TBD). Numbers from the Mac mini backend do not count as Pi numbers. |
| network | Client → public URL (Cloudflare) → Pi. Home network type TBD. Phone-hotspot round: TBD (optional). Target kind as recorded by the script: TBD (must be `public-hostname`, not `loopback`). |
| versions | Pose backend and size: TBD (from `session.model.pose`). Decision model: TBD (from the report's check rows). Report model: TBD (from `report.meta.model`). Provider pinned: TBD. OS, Python: TBD. |
| date | TBD |
| commit | Server commit TBD (from `GET /api/health`); tag TBD (proposed `x7b-before-<date>`), used as the 1/7 "before". |

Commands (run from the repo root on the client; `GC_ENV_FILE` points at the env file that holds
`GC_DEMO_CODE`, which the script sends as `Authorization: Bearer` and never prints):

```bash
scripts/health --url https://$GC_PUBLIC_HOST            # D7a5 tool; output TBD
# first: one run, stop if any station is fake
GC_BENCH_LABEL=fixed_clip uv run python scripts/bench_e2e.py --url https://$GC_PUBLIC_HOST \
    --video $GC_BENCH_CLIP --runs 1 --require-real
# then 10 runs per clip
GC_BENCH_LABEL=fixed_clip uv run python scripts/bench_e2e.py --url https://$GC_PUBLIC_HOST \
    --video $GC_BENCH_CLIP --runs 10 --out experiments/X7b_upload_budget/raw/<date>_fixed_clip.json
GC_BENCH_LABEL=ccby_curl_1 uv run python scripts/bench_e2e.py --url https://$GC_PUBLIC_HOST \
    --video $GC_CCBY_CLIP_10S --runs 10 --out experiments/X7b_upload_budget/raw/<date>_ccby_curl_1.json
# re-print a table from a raw file (no network)
uv run python scripts/bench_e2e.py --summarize experiments/X7b_upload_budget/raw/<date>_fixed_clip.json
```

Inputs (videos are not committed; only alias, length, resolution and sha256 are recorded — the script
uploads them under the alias as the file name):

| Alias | What | Length (s) | Resolution | sha256 |
|---|---|---|---|---|
| fixed_clip | Fixed dumbbell test clip, H.264 | TBD | TBD | TBD |
| ccby_curl_1 | First 10 s of the midterm CC BY bicep-curl clip (license: `docs/standards/SOURCES.md`) | TBD | TBD | TBD |

### How each segment is measured

| Segment | Source |
|---|---|
| Upload | Client: send `POST /api/jobs` → receive 202. |
| Queue | Server events: `upload` end event → first station `start` event (includes MCP connect and station loading). |
| Check & transcode | Job status `ms` of the ingest station (D7a2). |
| Load profile & standards | Job status `ms` of `profile` + `standards`. |
| Pose & rep count | Job status `ms` of `vision` (or `pose` + `count`). |
| Decision model | Job status `ms` of `judge`. |
| Write report | Job status `ms` of `coach` + `report_fallback`. |
| Verify | Job status `ms` of `verify`. |
| Save | Job status `ms` of `persist` + API finish (last station end → `done` event: report save, snapshot write). |
| Other stations | Stations not mapped above (e.g. `rest`, `rep_checks`, `system1_compare`, `retention`), listed under the table. |
| Gap | Total − sum of the rows above: poll granularity and report fetch. Negative when stations overlapped (parallel mode), or by the 202 return trip: Queue starts at the server's upload end, Upload ends when the client receives 202, so the two overlap by about half a round trip. |
| Total | Client: send upload → `GET /api/sessions/{id}/report` returns 200. Error ≤ one poll interval (default 0.5 s). |

Skipped stations (and stations without `ms`) are not counted; a segment with no station that ran is `TBD: no data`.
The script sends `consent_cloud=true` by default (so the cloud decision and report models run) and records it in the raw JSON.

A run is `FAKE` (kept in the raw JSON, left out of the tables and the conclusion) when any of these
holds: a stub MCP call, the fixture runner or the contract mock server (`health.runner` is `fixture` or `mock`), a fixture report or session, the report written without a
language model (`llm_fallback`), no verifier (`verified_by` is null), a fake pose backend or a fake
decision model.

## Numbers

All values in ms; p50 / p95 over 10 non-FAKE runs per clip.

### fixed_clip

| Segment | n | p50 (ms) | p95 (ms) | Slowest |
|---|---|---|---|---|
| Upload | TBD | TBD | TBD | TBD |
| Queue | TBD | TBD | TBD | TBD |
| Check & transcode | TBD | TBD | TBD | TBD |
| Load profile & standards | TBD | TBD | TBD | TBD |
| Pose & rep count | TBD | TBD | TBD | TBD |
| Decision model | TBD | TBD | TBD | TBD |
| Write report | TBD | TBD | TBD | TBD |
| Verify | TBD | TBD | TBD | TBD |
| Save | TBD | TBD | TBD | TBD |
| Other stations | TBD | TBD | TBD | — |
| Gap (total − sum) | TBD | TBD | TBD | — |
| Total | TBD | TBD | TBD | — |

### ccby_curl_1

| Segment | n | p50 (ms) | p95 (ms) | Slowest |
|---|---|---|---|---|
| Upload | TBD | TBD | TBD | TBD |
| Queue | TBD | TBD | TBD | TBD |
| Check & transcode | TBD | TBD | TBD | TBD |
| Load profile & standards | TBD | TBD | TBD | TBD |
| Pose & rep count | TBD | TBD | TBD | TBD |
| Decision model | TBD | TBD | TBD | TBD |
| Write report | TBD | TBD | TBD | TBD |
| Verify | TBD | TBD | TBD | TBD |
| Save | TBD | TBD | TBD | TBD |
| Other stations | TBD | TBD | TBD | — |
| Gap (total − sum) | TBD | TBD | TBD | — |
| Total | TBD | TBD | TBD | — |

Per-run rows (pose backend, decision model, report model, FAKE reasons) are printed by the script and
stored in the raw files; paste them here after the run. Raw files (one JSON per clip; each run keeps
the job status and event list verbatim): `raw/<date>_fixed_clip.json`, `raw/<date>_ccby_curl_1.json` — TBD.

Re-run by someone other than the author (command, exit code, output tail): TBD.

### Blocked on

Each of these must be merged and deployed on the Pi before a run can be non-FAKE:

- ROY-682 D1e: upload / job status / report API (the script reads only these endpoints).
- ROY-680 D7a2: the check-and-transcode station (until then that row is `TBD: no data`).
- ROY-681 D1i: every station on the main path is real (pose, decision model, report model, verifier).
- ROY-670 D2b: MediaPipe backend; ROY-668 X4c step 2: heavy vs full on the Pi.
- ROY-617 D7a5: public URL reaches the Pi.
- Stub flag (ROY-727, PM 12/11): D1c stub components mark `stub` only in the MCP response meta, so
  with the real orchestrator the job status `tool_calls[].stub` is always false today. ROY-727 adds
  `stub` to `mcp_call` events (D1d copies it from the response meta, D1e fills `ToolCall.stub`); the
  script reads both. Until it lands, also confirm with `uv run python scripts/mcp_names_check.py` on
  the Pi that it lists 0 stubbed components.
- ROY-727 (contract change): `report.meta.model`, the model that wrote the report (null on fallback),
  filled by D6a. Until it lands the script prints `unknown` in the report-model column.

## Conclusion

TBD — after the real runs: does total p95 stay within 120 000 ms for both clips, which segment is
the slowest (must match the script's `slowest:` line), and the direction for improving it.
Limits: single backend (Pi 5), one client network, poll interval adds up to one interval to Total.
Optimisation itself is a separate ticket.
