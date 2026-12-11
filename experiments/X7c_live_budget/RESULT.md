# X7c_live_budget: where live-mode latency goes, phone frame → cue back on the phone (ROY-664)

> **Status 2026-12-11: no numbers yet.** The tool (`scripts/live_budget.py`) and its tests are done. The loop run needs D7b1–D7b3, D14a and D14b merged, plus a pose model, so it will run on the Mac mini. The phone run needs a person. Every number cell below is `TBD`.
>
> Format: `experiments/_template/RESULT.md`.

## Question

In live mode, from the moment a phone frame leaves the phone until the rep count or cue shows up on the phone, which segment is slowest? The answer feeds the ROY-598 KPI "end-to-end latency (live)". That KPI's target is `TBD` ("measure first"). Boss sets the target.

These rules are fixed **before** the numbers:

- **Usefulness bound.** A cue has to arrive before the user finishes the next rep (about 2–3 s per curl rep), so a p95 over 1 s for "2nd faulty rep → cue on phone" counts as too slow.
- **Proposed target.** Take the p95 of "rep done → count on phone" from the phone run and round it up to the next 250 ms. If the phone run is `TBD`, use the loop p95 plus 250 ms and mark the target *provisional*.
- **Slowest segment.** Pick the segment with the largest p50 among uplink, wait + pose & count, cue decision and downlink. The rule wait (waiting for the 2nd faulty rep) does not count, because it comes from the rule, not the system.

## Setup

| Item | Value |
|---|---|
| machine | Loop sender ("program as phone"): Mac mini. Backend: TBD (Raspberry Pi 5 or Mac mini; same machine as X6a step 2). No hostnames or IPs. |
| phone | Phone run: TBD (model, OS, browser). |
| network | Loop: TBD (tailnet direct or relayed, from `tailscale status`). Phone run: TBD (mobile data). |
| pose backend | TBD (X4c live default, e.g. MoveNet Thunder 256; `GC_POSE_BACKEND`, model size, threads). |
| transport | TBD (the default from X6a/X6c; C1f names WebRTC as the main path). |
| versions | TBD (OS, Python, `aiortc`, `onnxruntime`). |
| date | TBD |
| commit | TBD (`meta.commit` in each raw file) |

### Segments and how each one is measured

| Segment | How | Clock |
|---|---|---|
| uplink (phone → backend) | X6a timecode samples (`--uplink`). D14a events do not say which frame finished a rep, so the D14a run cannot measure uplink per rep. | X6a's method |
| wait in queue / pose & count | `t_pose_start − t_recv` and `t_pose_done − t_pose_start`. **TBD by decision**: D14a's `timing` has no `t_pose_start`, and PM (for Boss) decided on 2026-12-11 to report only the combined row below and leave the contract alone. A separate small ticket adds `t_pose_start` if the split is ever needed. | backend only |
| wait + pose & count | `t_pose_done − t_recv` on `rep_counted` | backend only |
| cue decision | `t_emit − t_pose_done` on `cue` | backend only |
| downlink (backend → phone) | `phone receive time − (event t − θ)`. θ is the clock offset from the ping/pong with the shortest round trip (Cristian). The error bound is ±(shortest round trip ÷ 2) and is printed under the table. **Estimate.** | offset-corrected |
| rep done → count on phone | uplink + (`t_emit − t_recv`) + downlink. Uplink has no per-rep pairing, so p50/p95 are sums of the part p50s/p95s (conservative). | mixed, labelled |
| 2nd faulty rep → cue on phone | Same as above, using the `cue` event. | mixed, labelled |
| rule: wait for the 2nd faulty rep | `t_recv(cue) − t_recv(rep_counted of reps[0])`. Listed on its own row, not counted as system delay. | backend only |
| set end → report ready | Phone receive time of `report_ready` − that of `set_end` | phone only |
| report steps (decision model, write report, verify) | `trace.stages[].ms` from `GET /api/sessions/{session_id}/report`, fetched after `report_ready`. The C1f `report_ready` carries no `job_id`. | backend only |

Never subtracted: one machine's raw clock from another machine's raw clock. The tool flags any backend segment that is negative or longer than 60 s as a clock mismatch and exits with code 3.

Not included: camera capture (the loop has no camera; on the phone run it can't be measured), how late the counting rule decides a rep is done, and voice playback (D8d5).

Commands. Run them on the Mac mini from the repo root. **The backend** must be started with `GC_LIVE_TIMING=1`. The ticket's command also puts it in front of the client, which does nothing there (it is only copied into `meta.client_env`). The demo code is read from `GC_DEMO_CODE` and never printed.

```bash
# loop, current settings
uv sync --extra live
GC_LIVE_TIMING=1 uv run python scripts/live_budget.py --url $GC_BASE --transport webrtc \
  --video $GC_BENCH_CLIP --alias fixed_clip --fps 15 --label before
# loop again with the X6a / X6c suggested settings (env only: resolution, fps, threads, transport)
GC_LIVE_TIMING=1 uv run python scripts/live_budget.py --url $GC_BASE --transport <X6a/X6c> \
  --video $GC_BENCH_CLIP --alias fixed_clip --fps <X6a/X6c> --long-side <X6a/X6c> --label after
# before/after side by side, with X6a uplink samples
uv run python scripts/live_budget.py --from-events experiments/X7c_live_budget/raw/<before>.json \
  experiments/X7c_live_budget/raw/<after>.json --uplink <X6a uplink samples>.json
# phone run: events file uploaded from the diagnostic page
uv run python scripts/live_budget.py --from-events runs/probe/<file>.json
```

Inputs: `fixed_clip` or `ccby_curl_1`, the same aliases and sha256 as X4c. The clip is only a frame source and is not in the repo. Each raw file records only the alias and the sha256.

## Numbers

### Loop (program as phone), before / after X6a + X6c settings

| segment (ms, p50 / p95) | before | after |
|---|---|---|
| uplink (phone → backend, X6a timecode) | TBD | TBD |
| wait in queue | TBD (no `t_pose_start`; combined row only, PM 2026-12-11) | TBD |
| pose & count | TBD (no `t_pose_start`; combined row only, PM 2026-12-11) | TBD |
| wait + pose & count | TBD | TBD |
| cue decision | TBD | TBD |
| downlink (backend → phone, estimated) | TBD | TBD |
| **rep done → count on phone** | TBD | TBD |
| **2nd faulty rep → cue on phone** | TBD | TBD |
| rule: wait for the 2nd faulty rep (not system delay) | TBD | TBD |

Settings changed between before and after: TBD.

### Phone run (default transport, mobile data)

TBD: needs a person with a phone for about 5 minutes. If nobody is available, this table stays TBD. It has the same rows as the loop table. Camera capture is not included.

### Set end → report

| segment (ms, p50 / p95) | before |
|---|---|
| set end → report ready (phone clock) | TBD |
| report step: decision model | TBD |
| report step: write report | TBD |
| report step: verify | TBD |

Raw files: `experiments/X7c_live_budget/raw/` (none yet).

### Gaps found in the prerequisite branches (2026-12-11, read-only)

These were reported, not fixed here, because the ticket says not to change the engine. PM (for Boss) decided all three on 2026-12-11.

1. **No pose-start stamp.** D14a's `timing` has only `t_recv`, `t_pose_done` and `t_emit`, so "wait" and "pose & count" cannot be split. **Decision:** report only the combined "wait + pose & count" and leave the contract alone. If the split is ever needed, a separate small ticket adds `t_pose_start` to C1f (`timing` is a strict object), and the tool then prints the split automatically.
2. **Mixed clocks.** D7b2 (`webrtc.py`) and D7b3 (`ws_jpeg.py`) stamp `Frame.t_recv` with `time.monotonic()`, but D14a's engine clock defaults to `time.time`. So `t_pose_done − t_recv` would be about 1.7e9 s. The tool exits 3 on this instead of printing it. **Decision:** D14a (ROY-627) switches to `time.monotonic` everywhere.
3. **No `pong` and no `seq`/`t` on events.** C1f says `ping` gets a `pong` that echoes `t_client`, and every event carries `seq` and `t`. D7b3 answers `ping` with `stats`, and no branch stamps `t`. Until that changes, the downlink rows stay TBD. **Decision:** the transports add both (D7b3 ROY-649, D7b2 ROY-640).
4. **No frame identity in events.** Uplink comes from a separate X6a timecode run with the same transport and settings, not from the D14a run itself.

## Conclusion

TBD (no numbers yet).

- Slowest segment: TBD.
- Proposed end-to-end target for the KPI: TBD, by the rule in Question. Boss decides.
- Limits of this measurement: camera capture is excluded, the loop is not a phone, downlink is an estimate (±ε printed with the table), and uplink comes from a separate X6a run.
- Next: once the prerequisites merge and include fixes 2 and 3, run the loop on the Mac mini. Then do the phone run.
