# X6b_live_loopback: How much CPU does a Raspberry Pi 5 spend receiving live video over WebRTC vs WebSocket JPEG?

> Status: **tool ready, not measured yet.** Every number below is `TBD`. The Pi run needs a time slot that Boss
> schedules, after X4a (ROY-658) and D7a4 (ROY-639) are merged. Paseo sessions do not touch the Pi
> (PM decision 2026-12-11 on ROY-630).

## Question

Live mode sends the phone camera to the backend on a Raspberry Pi 5. The Pi has no hardware H.264 decoder, and
aiortc receives and reassembles packets in pure Python. There are no public numbers for aiortc decoding 480p or 720p
on a Pi 5. This experiment uses a program as the phone (`scripts/live_replay.py` on the Mac mini) and asks:

1. For each transport (WebRTC with H.264, WebRTC with VP8, WebSocket JPEG) × resolution (640×480, 1280×720)
   × frame rate (15, 30), what frame rate does the Pi actually receive, what round-trip latency do we see
   (p50 and p95), how many frames are dropped, and how much CPU does the backend process use?
2. Do these numbers still hold while the live pose model runs on every frame (X4c's live pick)?
3. Over 10 minutes, does the stream stall, and does latency grow?

The answer sets the live defaults: resolution, frame rate, and default transport. It also sets what to do when the
Pi cannot keep up. This experiment only recommends. Changing the product default is the lead's decision.

### Decision rules (fixed before any number)

A **cell passes** when all four hold:
- received fps ≥ 95 % of the target (≥ 14.25 at 15 fps, ≥ 28.5 at 30 fps)
- latency p95 ≤ 300 ms
- frames lost (sent − received) ≤ 2 % of frames sent
- backend CPU ≤ 200 % of one core (the Pi 5 has 4 cores; this leaves 2 for the rest of the backend)

Only cells measured **with the pose model running** set the defaults. Cells without the pose model explain the
cost; they never decide anything.

1. **Default transport.** WebRTC if the 640×480 @ 15 cell passes with the pose model for at least one codec.
   Otherwise: "default is WebSocket JPEG, WebRTC stays an option" (rule from ROY-630).
2. **WebRTC codec.** Among passing codecs, the one with lower backend CPU. If CPU is within 10 % of each other,
   pick the one with lower p95.
3. **Resolution.** 1280×720 only if its cell passes with the pose model *and* its p95 is at most 1.5× the
   640×480 p95. Otherwise 640×480.
4. **Frame rate.** 30 only if the 30 fps cell passes with the pose model at the chosen resolution. Otherwise 15.
5. **Below 15 fps** (no cell with the pose model reaches 14.25 fps): use WebSocket JPEG at long side 480 and
   10 fps (C1f's suggested fallback); the engine keeps analysing only the newest frame, as D7b1 already does.
   If even that fails, live mode is not offered on the Pi and upload mode is the demo.
6. **Soak.** The chosen configuration passes the 10-minute run if no `stalled` or `closed` event arrives, and the
   last minute's p95 is at most 1.5× the first minute's p95.

## Setup

| Item | Value |
|---|---|
| machine | Sender: Mac mini M4 16GB. Receiver: Raspberry Pi 5 8GB. TBD (confirm at run time). |
| network | Tailnet between the two. Signalling and WebSocket go through `tailscale serve` (TLS proxy on the Pi); WebRTC media goes over UDP between the two tailnet addresses. Direct or relayed: TBD (`tailscale status`). |
| versions | TBD: OS, Python, aiortc, av, opencv (printed in every raw JSON under `sender`; Pi side from `uv pip list`). |
| date | TBD |
| commit | TBD |

How a frame is timed: the sender draws a time code (a strip of black and white squares, layout in
`src/groundedcoach/stream/probe/clock.py`) on top of every frame, using its own monotonic clock in ms. The Pi runs
the probe engine (`GC_LIVE_ENGINE=groundedcoach.stream.probe.engine`), which decodes the time code and sends back a
`probe_echo` event on the same connection (WebRTC DataChannel or WebSocket). Latency is "encode + uplink + decode on
the Pi + event back", measured on the sender's clock only, so the two machines need no clock sync. Camera capture is
not included.

- Received frames and dropped frames come from the live session status (`GET /api/live/sessions/{live_id}`, D7b1).
  "dropped" means a newer frame replaced the frame before the engine took it. "lost" means frames sent minus frames
  received.
- Backend CPU comes from `probe_echo.cpu_s`, the backend process's own `/proc/self/stat` utime + stime, over the
  whole cell. 100 % = one core. It includes the probe engine's own work, which is JPEG decode (WebSocket) and time-code
  decode, about 0.3 ms per frame on a desktop CPU.
- The WebSocket cells send JPEG at quality 70. The WebRTC cells use aiortc's own rate control. aiortc's defaults are
  VP8 up to 1.5 Mbps and H.264 up to 3 Mbps. The diagnostics page caps browsers at 1.5 Mbps.
- D7b3 drops WebSocket frames above `GC_WS_MAX_FPS` (default 20), so the 30 fps WebSocket cells are capped at
  20 by design unless the Pi sets it higher. Record the value used: TBD.
- A cell is **sender-limited** when sent fps < 95 % of the target (the Mac mini's aiortc encoder did not keep up).
  Such a cell says nothing about the Pi: mark it TBD with that reason and re-run it, do not use it in the rules.

Steps on the day (the order matters, and every step is undone at the end):

```bash
# Mac mini: confirm the path is direct, not relayed
tailscale status

# Pi (Boss's slot): note the current state, then start the backend with the probe engine
bash deploy/pi/status.sh                     # paste the output (state before)
#   restart the backend with GC_LIVE_ENGINE=groundedcoach.stream.probe.engine
#   (pose rows: also GC_PROBE_POSE=1 and GC_POSE_BACKEND=<X4c live pick>)
bash deploy/tailscale/serve.sh on

# Mac mini
export GC_BASE=https://<pi>.<tailnet>.ts.net GC_DEMO_CODE=...   # code only from the env file
bash experiments/X6b_live_loopback/run_matrix.sh matrix nopose
#   (Pi: restart with GC_PROBE_POSE=1)
bash experiments/X6b_live_loopback/run_matrix.sh matrix pose
bash experiments/X6b_live_loopback/run_matrix.sh soak pose <transport> <codec> <size> <fps>   # chosen config

# Lead's re-run of one row (must be within 15 % of the table on received fps and p50)
uv run python scripts/live_replay.py --url $GC_BASE --transport webrtc --width 640 --height 480 --fps 15 --seconds 60 --clock

# Pi: put everything back
bash deploy/tailscale/serve.sh off
#   restart the backend the way it ran before (X4a scripts)
tailscale serve status; bash deploy/pi/status.sh   # paste both outputs (state after)
```

Inputs: synthetic frames only (`--clock`): a moving coloured background with a frame number. No video files.

## Numbers

Raw files: `raw/<label>_<cell>.json` (one per cell, written by `live_replay.py --out`) and `raw/<label>_<cell>.log`.
The table is printed by `uv run python scripts/live_replay.py --table raw/<label>_*.json`.

Columns: sent fps = frames the sender sent ÷ seconds; received fps = frames received by the Pi ÷ seconds; p50/p95 = round-trip latency in ms; dropped = frames
the engine never saw (overwritten); lost = sent − received; backend CPU = % of one core; unreadable = echoes whose
time code could not be read.

### Without the pose model (`nopose`)

| run | transport | codec | size | target fps | sent fps | received fps | p50 ms | p95 ms | dropped | lost | backend CPU % | unreadable |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| nopose_ws_640x480_15 | ws | jpeg | 640x480 | 15 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-h264_640x480_15 | webrtc | h264 | 640x480 | 15 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-vp8_640x480_15 | webrtc | vp8 | 640x480 | 15 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_ws_640x480_30 | ws | jpeg | 640x480 | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-h264_640x480_30 | webrtc | h264 | 640x480 | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-vp8_640x480_30 | webrtc | vp8 | 640x480 | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_ws_1280x720_15 | ws | jpeg | 1280x720 | 15 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-h264_1280x720_15 | webrtc | h264 | 1280x720 | 15 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-vp8_1280x720_15 | webrtc | vp8 | 1280x720 | 15 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_ws_1280x720_30 | ws | jpeg | 1280x720 | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-h264_1280x720_30 | webrtc | h264 | 1280x720 | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| nopose_webrtc-vp8_1280x720_30 | webrtc | vp8 | 1280x720 | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |

TBD reason for every row: not run yet. Waits for Boss's Pi slot after X4a and D7a4 merge.

### With the pose model (`pose`, X4c's live pick on every frame)

Same 12 rows, label `pose`: TBD (same reason).

### 10-minute soak (chosen configuration, with the pose model)

| minute | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| p95 ms | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |

Stalls or closes during the run (`events` in the raw JSON): TBD.

### Lead's re-run

Command, exit code and last lines of output: TBD. Difference from the table row (received fps, p50): TBD.

## Conclusion

TBD. Apply the decision rules above to the `pose` table and the soak. Write the recommended resolution, frame rate,
default transport and codec, and the below-15-fps fallback. Hand the recommendation to the lead.

Limits, written now so they are not forgotten:
- A program on a Mac mini is not a phone. Phone encoders, Wi-Fi or mobile data, and TURN are X6c.
- Over the tailnet the WebSocket cells go through `tailscale serve`'s TLS proxy. Production uses Cloudflare Tunnel,
  which is similar but not the same.
- This is not per-stage latency inside the live engine (X7c).
