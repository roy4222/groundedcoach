# X4c_pi_pose: pose model speed on Raspberry Pi 5 (ROY-668)

> **The step 1 part of this page is pure inference.** It times only "RGB frame in → keypoints out". It does **not** include video decode, tracking, smoothing, rep counting or MCP, so it is **not** an end-to-end number. Step 2 is the product pipeline end to end (decode, pose, tracking, counting); its soak part is still TBD.
>
> Format: `experiments/_template/RESULT.md`. Each section has a step 1 part and a step 2 part.

## Question

**Step 1 (pure inference).** Can a Raspberry Pi 5 run MediaPipe Pose Landmarker heavy and full, and MoveNet Thunder, fast enough for upload mode (pose stage of a 60 s clip within a proposed 90 s budget) and for live mode (≥ 15 fps)? The answer picks the upload model, the live model and the core count. lite and Lightning are reference rows. The decision rules are fixed in Setup, before the numbers.

**Step 2 (end to end).** The same questions through the product pipeline (`gc analyze` and the per-frame core `analysis.FrameProcessor`, product venv), plus live load at 15 fps and a ≥ 10-minute soak. The upload-path and live-load tables need only D2a1, D2a2 and D2b, which are merged. The soak runs the whole upload-to-report path through the local API, so it waits for X4a step 2 and D1f (TBD).

## Setup

### Step 1

| Item | Value |
|---|---|
| machine | Raspberry Pi 5 Model B Rev 1.1, aarch64 (Cortex-A76), 4 cores, 16 GB RAM (`MemTotal` 16607600 kB). Load average 0.00 0.07 0.10 just before run 1 (`2026-12-11.env.txt`); run 2 started right after run 1. |
| network | n/a (everything local on the Pi) |
| versions | Debian GNU/Linux 13 (trixie), kernel `6.18.34+rpt-rpi-2712`, `vcgencmd version` 2025/11/27. Python 3.13.5 in the measurement venv `~/fitness_coach/gc-final/.bench-venv` (built by `run_all.sh`; **not** the product venv). `pip freeze`: `mediapipe==1.3.0`, `onnxruntime==1.32.0`, `opencv-python-headless==5.1.0.x`, `opencv-contrib-python==5.1.0.x` (pulled in by mediapipe; both ship `cv2`, same version), `numpy==2.5.5`. Models in the table below. |
| date | 2026-12-11; run 1 01:05–01:28 UTC, run 2 01:28–01:50 UTC |
| commit | run 1: `07a2bbd` · run 2 (the tables in Numbers): `c2a590a` · Mac parity: `1aeae92`. `bench_infer.py` differs between them only in the whole-clip `rep_t_s` note (added in `c2a590a`) and the `GC_BENCH_HOST` label (added in `1aeae92`); `run_all.sh` changes are housekeeping (empty CSV first, board line, `GC_BENCH_SANITY`). Review round 1 changed only error-text scrubbing, the exit code of short rows, CSV line ends, the trailing space in the env file, the host label and the pinned versions in `run_all.sh`. Review round 2 masked the OpenCV build number and pinned `opencv-python-headless==5.1.0.*`. The timed code path is unchanged. |

Command(s) used, copied exactly. On the Mac mini, for both runs:

```bash
ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/app && timeout 4200 bash experiments/X4c_pi_pose/infer/run_all.sh; echo "run_all_rc=$?"'
```

Mac mini parity run, from the repo root. `T` is a temporary directory with a venv of the same versions and the same model files; `V` is the path of `fixed_clip`; `OUT` is the CSV.

```bash
for spec in mediapipe:heavy mediapipe:full mediapipe:lite movenet:thunder movenet:lightning; do GC_BENCH_HOST=mac-mini GC_BENCH_ENV=/nonexistent "$T/venv/bin/python" experiments/X4c_pi_pose/infer/bench_infer.py --backend ${spec%%:*} --variant ${spec#*:} --threads 4 --video "$V" --label fixed_clip --frames 0 --warmup 0 --role mac_parity --models-dir $T/models --out "$OUT"; done
```

Inputs. Code goes to `~/fitness_coach/gc-final/app/` as `git archive HEAD` (X4a's `push.sh` once it lands).

Models (in `~/fitness_coach/gc-final/models/`, not in the repo):

| model | file | bytes | sha256 (first 16) | source |
|---|---|---:|---|---|
| MediaPipe Pose Landmarker lite | `pose_landmarker_lite.task` | 5 777 746 | `59929e1d1ee95287` | Hugging Face `litert-community/MediaPipe-PoseLandmarker-Lite` |
| MediaPipe Pose Landmarker full | `pose_landmarker_full.task` | 9 398 198 | `4eaa5eb7a9836522` | Hugging Face `litert-community/MediaPipe-PoseLandmarker-Full` |
| MediaPipe Pose Landmarker heavy | `pose_landmarker_heavy.task` | 30 664 242 | `64437af838a65d18` | Hugging Face `litert-community/MediaPipe-PoseLandmarker-Heavy` |
| MoveNet Lightning v4 (192) | `115L/model_float32.onnx` | 9 426 931 | `cef71b1defc141f5` | midterm model set (PINTO 115), same file as the product's `GC_MODEL_DIR` |
| MoveNet Thunder v4 (256) | `115T/model_float32.onnx` | 25 095 241 | `27b253e0606fc955` | same |

Videos (not in the repo; only aliases and hashes are recorded):

| alias | what | codec | resolution | fps | length | frames | sha256 |
|---|---|---|---|---:|---:|---:|---|
| `fixed_clip` | close-up dumbbell curl from the project owner (portrait) | H.264 | 1080×1920 | 30 | 42.5 s | 1276 | `63191d7b42913d969932821437d067adc89590e1de7788c62c7cbe5dce6b9d37` |
| `ccby_curl_1` | CC BY curl clip from the midterm test set (3/4 side view) | H.264 | 1280×720 | 23.98 | 35.1 s | 841 | `a1e1e0db220f199240566e5601725c04fb85998d149aab4f547bb6c5556e9d5f` |

#### How to rerun

Prerequisites on the Pi (none of them in the repo): model files in `~/fitness_coach/gc-final/models/` (names in the Models table above), the two clips, and `~/fitness_coach/gc-final/private/bench.env` with

```sh
GC_BENCH_VIDEO=<path of fixed_clip>
GC_BENCH_LABEL=fixed_clip
GC_BENCH_VIDEOS="fixed_clip=<path>,ccby_curl_1=<path>"
```

- One row (MoveNet Thunder, 4 threads, `fixed_clip`). `$GC_BENCH_VIDEO` is empty on the Pi side, so the script falls back to `bench.env`:

  ```sh
  ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/app && ~/fitness_coach/gc-final/.bench-venv/bin/python experiments/X4c_pi_pose/infer/bench_infer.py --backend movenet --variant thunder --video $GC_BENCH_VIDEO --frames 300 --threads 4'
  ```

- Offline tests of the helpers (counter, env file, path scrubbing, exit codes, LF), on any machine. `scripts/verify` does not collect them, because they are outside `tests/`:

  ```sh
  uv run pytest experiments/X4c_pi_pose/infer/test_bench_infer.py -q
  ```

- Whole matrix (about 23 minutes; writes `infer/raw/<date>.csv` on the Pi, exit 0 when every required row is `ok`):

  ```sh
  ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/app && bash experiments/X4c_pi_pose/infer/run_all.sh'
  ```

#### Method

- **Frame rate fed to the models**: every frame of each clip, in order, with no downsampling or `--max-fps` cap. That is 30 fps for `fixed_clip` and 23.98 fps for `ccby_curl_1`. Per-frame ms does not depend on the input rate. The 60 s upload estimates in Conclusion multiply it by the number of frames a clip would have (1800 at 30 fps, 3600 at 60 fps). This ticket does not set a sampling cap; that belongs to the ticket that owns the CLI and settings (PM decision, 12/11).
- One run = one model × one core count × one video. Frames are read in order from the start of the clip: 30 warm-up frames, then 300 timed frames. MediaPipe runs in VIDEO mode (`num_poses=1`, default confidences) — the mode the product will use. Timestamps increase strictly.
- **ms** = wall time per frame of "RGB frame → keypoints". MediaPipe: `mp.Image` + `detect_for_video`. MoveNet: letterbox resize + `session.run` (same letterbox and session options as `src/groundedcoach/vision/pose.py`); `run_ms_p50` is `session.run` alone. Decode (OpenCV FFmpeg backend with `CAP_PROP_N_THREADS=1`, checked on the Pi: 1 instead of the default 4, so no decoder threads run during inference) and BGR→RGB are outside the timer.
- **fps** = 1000 / mean ms (inference only).
- **Core count** (the two backends are limited differently):
  - MoveNet: onnxruntime `intra_op_num_threads` = 2 or 4 (inter 1, spinning off, as in the product). The process itself is not pinned.
  - MediaPipe 1.3.0 has no thread option (`BaseOptions` has only model path / buffer, delegate, NPU dir), so the run re-executes itself under `taskset -c 0-1` or `0-3`.
- **CPU %** = process CPU time ÷ wall time during the timed calls (100 % = one core, 400 % = all four).
- **RSS peak** = `ru_maxrss` of the whole process (decoder + model + Python).
- **Temperature / throttling**: `vcgencmd measure_temp` and `get_throttled` through `groundedcoach.eval.pi_probe`, read before the model loads and after the last timed frame. Raw lines: `infer/raw/<date>.vcgencmd.txt`. 15 s pause between runs, no active cool-down.
- **detected %** (sanity only, not accuracy): MediaPipe = a pose was returned; MoveNet = the product tracker's "trusted person" rule (torso mean score ≥ 0.3).
- **reps** (sanity only, whole clip): elbow < 70° = top, > 140° = bottom, 3 consecutive frames to switch, shoulder/elbow/wrist visibility ≥ 0.3 on the more visible arm; a rep = bottom → top.

#### Decision rules (written before the numbers; proposed, not calibrated)

Fixed before the full matrix ran; at that point only two smoke runs (heavy on 2 cores, Thunder on 4 cores, 30–60 frames) had been seen. The budget and thresholds come from the ticket.

1. **Upload mode.** Estimate the pose stage of a 60-second clip **recorded at 30 fps** → 1800 frames. Estimate = 1800 × mean ms ÷ 1000, using the **4-core** row and the **slower of the two videos**. Upload jobs run alone, so all four cores are available.
   - *Correction after review round 1:* the first version of this rule called 30 fps "the product's default sampling". It is not. `gc analyze` runs every frame by default: `--max-fps` defaults to `None` (`src/groundedcoach/cli.py:158`), and `src/groundedcoach/vision/video.py:56` then sends every frame. Only `scripts/pi_bench.sh` passes `--max-fps 30`. The arithmetic (1800 frames) is unchanged. The premise is: the clip is ≤ 30 fps, or the upload path caps sampling at 30 fps. Both test clips are ≤ 30 fps (30 and 23.98).
   - Budget: **90 s** for the pose stage (proposal; Boss has not confirmed).
   - heavy ≤ budget → heavy. Else full ≤ budget → full. Else fall back to MoveNet Thunder and report to the lead (another option: host on the Mac mini).
   - This is a lower bound: decode, tracking and counting add time. Step 2 checks it end to end.
2. **Live mode.** A model "holds" if its inference fps ≥ 15 with **2 cores**, on the slower of the two videos (the other 2 cores are left for decode, transport and the server). Priority: heavy, full, Thunder; use the first that holds. If none holds, check ≥ 10 fps with the same rows; if none holds that either, report to the lead. lite and Lightning are reference only: on 12/10 both miscounted the fixed clip on the Mac mini (lite +2 reps, Lightning 0 reps).
3. The priority above rests on **one video** (the Mac mini 12/10 count on `fixed_clip`). It is not an accuracy result.

### Step 2

Machine, versions, date and commit: TBD (filled in from `e2e/raw/<stamp>.env.txt` when the run ends).

#### Decision rules (written before the numbers; proposed, not calibrated)

Committed while the full step-2 matrix was running and before any of its numbers were read. Seen before writing them: the step-1 tables above, and one smoke run (10 s live, 2 cores, `fixed_clip`, MoveNet Lightning and MediaPipe full only) that checked the scripts end to end. The budget, the 15 fps target and the priority order come from the ticket; the 15-frames-per-rep floor comes from ROY-627.

1. **Upload mode.** Estimate the analysis stage of a 60 s clip recorded at 30 fps as 1800 ÷ `e2e_fps`. `e2e_fps` is what `gc analyze` itself reports: decode + pose + counting for every frame, measured from the first frame to the last (model load and the session write are not in it; they are listed separately as the process wall time). Use the **4-core** row and the **slower of the two videos**.
   - Budget: **90 s** (proposal; Boss has not confirmed).
   - Priority heavy → full → Thunder; take the first that fits. If only Thunder fits, report to the lead. If none fits, the Pi does not cope in upload mode: report, with the levers (sampling cap, Mac mini host).
   - Same premise as step 1: the clip is ≤ 30 fps or the upload path caps sampling at 30 fps (`scripts/pi_bench.sh` passes `--max-fps 30`; both test clips are ≤ 30 fps, so every frame is analysed).
2. **Live mode.** A model **holds at F fps** if, in the live-load run with **2 cores** (`taskset -c 0-1`; the other two cores are left for transport and the servers), on **both** videos:
   - dropped frames ≤ **1 %** of the frames offered over the 2 minutes (no sustained dropping), and
   - processed fps ≥ 0.98 × F, and
   - every counted rep got ≥ **15** processed frames (ROY-627). This only bites when reps are short: in these two clips a rep lasts about 3–4 s.
   - Priority heavy → full → Thunder at **15 fps**; take the first that holds. If none holds with 2 cores, say whether it holds with 4 (= the whole Pi, nothing left for the servers).
   - If none holds at 15 fps, re-run the candidates at **10 fps** and apply the same three tests. A 10 fps result is valid only for reps of ≥ 1.5 s (15 frames ÷ 10 fps), so it is reported together with that limit; on ROY-627's 1-second reps it fails by arithmetic (10 frames).
   - lite and Lightning are reference rows, as in step 1.
3. **Core count.** The smallest core count with which the chosen live model holds. For upload mode, report whether 2 and 4 cores differ (step 1 found MediaPipe 1.3.0 uses one core).
4. **Does the Pi cope?** Yes if the upload model fits the budget **and** a live model holds at 15 fps with 2 cores, with `get_throttled` = `0x0` throughout. Otherwise say which part fails and suggest the host the ticket names (Mac mini).
5. These rules rest on two videos, one of them with known reps (`fixed_clip`). Throttling (`get_throttled` ≠ `0x0`) in any row is reported next to that row.

## Numbers

### Step 1

#### Speed, run 2

All 20 speed rows and 5 sanity rows ended `status=ok`. `get_throttled` was `throttled=0x0` before and after every run in both rounds; the hottest reading after a run was 60.4 °C. Each run lasts at most about 3.5 minutes, so this is **not** a soak test (step 2 does ≥ 10 minutes).

#### `fixed_clip` — 1080x1920, 30.00 fps, 1276 frames, sha256 `63191d7b42913d969932821437d067adc89590e1de7788c62c7cbe5dce6b9d37`

| model | cores | ms p50 | ms p95 | fps | run ms p50 | detected % | CPU % | RSS peak MB | temp °C before → after | get_throttled before → after | status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| MediaPipe heavy | 2 (`taskset:0-1`) | 152.37 | 175.51 | 6.60 | n/a | 93.3 | 100 | 364 | 52.1 → 56.0 | 0x0 → 0x0 | ok |
| MediaPipe full | 2 (`taskset:0-1`) | 42.79 | 67.61 | 21.09 | n/a | 69.0 | 101 | 296 | 52.7 → 55.4 | 0x0 → 0x0 | ok |
| MoveNet Thunder | 2 (`ort_intra:2`) | 79.73 | 80.05 | 12.54 | 70.39 | 72.0 | 177 | 224 | 51.0 → 55.4 | 0x0 → 0x0 | ok |
| MediaPipe lite (ref) | 2 (`taskset:0-1`) | 29.91 | 54.00 | 31.61 | n/a | 88.3 | 102 | 295 | 51.6 → 53.2 | 0x0 → 0x0 | ok |
| MoveNet Lightning (ref) | 2 (`ort_intra:2`) | 22.68 | 22.86 | 44.04 | 18.28 | 51.0 | 170 | 177 | 51.6 → 53.8 | 0x0 → 0x0 | ok |
| MediaPipe heavy | 4 (`taskset:0-3`) | 153.23 | 176.99 | 6.53 | n/a | 93.3 | 101 | 364 | 50.5 → 55.4 | 0x0 → 0x0 | ok |
| MediaPipe full | 4 (`taskset:0-3`) | 43.29 | 68.07 | 20.83 | n/a | 69.0 | 103 | 295 | 51.0 → 53.2 | 0x0 → 0x0 | ok |
| MoveNet Thunder | 4 (`ort_intra:4`) | 58.86 | 59.97 | 16.93 | 49.41 | 72.0 | 295 | 223 | 51.0 → 58.2 | 0x0 → 0x0 | ok |
| MediaPipe lite (ref) | 4 (`taskset:0-3`) | 30.16 | 54.19 | 31.36 | n/a | 88.3 | 105 | 284 | 53.2 → 53.8 | 0x0 → 0x0 | ok |
| MoveNet Lightning (ref) | 4 (`ort_intra:4`) | 18.81 | 23.04 | 52.19 | 14.42 | 51.0 | 263 | 177 | 51.0 → 56.0 | 0x0 → 0x0 | ok |

#### `ccby_curl_1` — 1280x720, 23.98 fps, 841 frames, sha256 `a1e1e0db220f199240566e5601725c04fb85998d149aab4f547bb6c5556e9d5f`

| model | cores | ms p50 | ms p95 | fps | run ms p50 | detected % | CPU % | RSS peak MB | temp °C before → after | get_throttled before → after | status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| MediaPipe heavy | 2 (`taskset:0-1`) | 151.60 | 152.24 | 6.59 | n/a | 100.0 | 100 | 322 | 51.0 → 53.2 | 0x0 → 0x0 | ok |
| MediaPipe full | 2 (`taskset:0-1`) | 41.31 | 41.68 | 24.19 | n/a | 100.0 | 101 | 260 | 51.6 → 53.2 | 0x0 → 0x0 | ok |
| MoveNet Thunder | 2 (`ort_intra:2`) | 73.21 | 73.62 | 13.63 | 70.34 | 100.0 | 184 | 194 | 49.9 → 56.0 | 0x0 → 0x0 | ok |
| MediaPipe lite (ref) | 2 (`taskset:0-1`) | 28.62 | 28.93 | 34.94 | n/a | 100.0 | 102 | 260 | 51.6 → 53.2 | 0x0 → 0x0 | ok |
| MoveNet Lightning (ref) | 2 (`ort_intra:2`) | 22.72 | 22.84 | 44.01 | 18.40 | 100.0 | 170 | 149 | 50.5 → 53.8 | 0x0 → 0x0 | ok |
| MediaPipe heavy | 4 (`taskset:0-3`) | 151.51 | 152.65 | 6.57 | n/a | 100.0 | 101 | 321 | 49.9 → 53.8 | 0x0 → 0x0 | ok |
| MediaPipe full | 4 (`taskset:0-3`) | 41.32 | 41.83 | 24.06 | n/a | 100.0 | 104 | 270 | 49.9 → 53.2 | 0x0 → 0x0 | ok |
| MoveNet Thunder | 4 (`ort_intra:4`) | 52.72 | 54.02 | 18.86 | 49.84 | 100.0 | 319 | 195 | 50.5 → 58.2 | 0x0 → 0x0 | ok |
| MediaPipe lite (ref) | 4 (`taskset:0-3`) | 28.62 | 28.93 | 34.82 | n/a | 100.0 | 106 | 263 | 50.5 → 52.7 | 0x0 → 0x0 | ok |
| MoveNet Lightning (ref) | 4 (`ort_intra:4`) | 18.59 | 22.79 | 52.42 | 14.26 | 100.0 | 259 | 147 | 50.5 → 54.9 | 0x0 → 0x0 | ok |

#### Repeatability (run 1 vs run 2)

Same matrix, run back to back (run 1 on `07a2bbd`, run 2 on `c2a590a`; the timed code path is the same). Largest difference in ms p50: **1.6 %**.

| model | cores | video | run 1 ms p50 | run 2 ms p50 | Δ |
|---|---|---|---:|---:|---:|
| MediaPipe heavy | 2 | `fixed_clip` | 152.73 | 152.37 | -0.2 % |
| MediaPipe full | 2 | `fixed_clip` | 42.71 | 42.79 | +0.2 % |
| MoveNet Thunder | 2 | `fixed_clip` | 79.71 | 79.73 | +0.0 % |
| MediaPipe lite (ref) | 2 | `fixed_clip` | 30.18 | 29.91 | -0.9 % |
| MoveNet Lightning (ref) | 2 | `fixed_clip` | 22.71 | 22.68 | -0.1 % |
| MediaPipe heavy | 4 | `fixed_clip` | 152.88 | 153.23 | +0.2 % |
| MediaPipe full | 4 | `fixed_clip` | 42.98 | 43.29 | +0.7 % |
| MoveNet Thunder | 4 | `fixed_clip` | 59.03 | 58.86 | -0.3 % |
| MediaPipe lite (ref) | 4 | `fixed_clip` | 29.98 | 30.16 | +0.6 % |
| MoveNet Lightning (ref) | 4 | `fixed_clip` | 18.89 | 18.81 | -0.4 % |
| MediaPipe heavy | 2 | `ccby_curl_1` | 151.37 | 151.60 | +0.2 % |
| MediaPipe full | 2 | `ccby_curl_1` | 41.16 | 41.31 | +0.4 % |
| MoveNet Thunder | 2 | `ccby_curl_1` | 73.07 | 73.21 | +0.2 % |
| MediaPipe lite (ref) | 2 | `ccby_curl_1` | 28.60 | 28.62 | +0.1 % |
| MoveNet Lightning (ref) | 2 | `ccby_curl_1` | 22.47 | 22.72 | +1.1 % |
| MediaPipe heavy | 4 | `ccby_curl_1` | 151.70 | 151.51 | -0.1 % |
| MediaPipe full | 4 | `ccby_curl_1` | 41.34 | 41.32 | -0.0 % |
| MoveNet Thunder | 4 | `ccby_curl_1` | 52.38 | 52.72 | +0.6 % |
| MediaPipe lite (ref) | 4 | `ccby_curl_1` | 28.63 | 28.62 | -0.0 % |
| MoveNet Lightning (ref) | 4 | `ccby_curl_1` | 18.89 | 18.59 | -1.6 % |

#### Sanity check: same model behaviour on the Pi as on the Mac mini

Whole `fixed_clip` (1276 frames, no warm-up excluded), 4 cores, run 2. The Mac mini column is the **same script and the same model files** (sha256 above) in a temporary venv with the same versions (`mediapipe 1.3.0`, `onnxruntime 1.32.0`, `cv2 5.1.0`, Python 3.13.12), file `2026-12-11.mac_parity.csv`. The Mac run was repeated three times (only the last is kept, after the host label fix); detected % and reps were identical each time. The last column is the 12/10 Mac mini note from the ticket. Its script and its frame window were not kept. The 12/10 note describes its detected % as frames "within the exercise interval"; that is our reading of the note, not something this repo can prove. So it is not directly comparable.

| model | detected % Pi | detected % Mac mini (same script) | reps Pi | reps Mac mini (same script) | rep times Pi (s) | rep times Mac mini (s) | Mac mini 12/10 (other script): detected % / reps |
|---|---:|---:|---:|---:|---|---|---|
| MediaPipe heavy | 93.4 | 92.2 | 8 | 6 | 10.6, 11.6, 14.3, 18.9, 23.7, 28.7, 29.8, 33.5 | 10.3, 14.3, 18.9, 23.7, 28.7, 33.5 | 98.3 / 6 |
| MediaPipe full | 81.3 | 80.5 | 11 | 10 | 2.9, 4.3, 4.7, 6.4, 10.5, 14.1, 19.0, 23.8, 28.7, 33.5, 38.3 | 4.3, 4.7, 6.4, 10.5, 14.1, 18.7, 23.8, 28.7, 33.5, 38.7 | 88.3 / 11 |
| MoveNet Thunder | 84.6 | 84.6 | 6 | 6 | 10.3, 14.2, 18.8, 23.7, 28.7, 33.5 | 10.3, 14.2, 18.8, 23.7, 28.7, 33.5 | — / — |
| MediaPipe lite (ref) | 88.9 | 89.7 | 12 | 11 | 3.0, 4.3, 8.2, 10.5, 14.1, 15.1, 19.4, 24.1, 28.9, 33.5, 38.4, 41.6 | 3.0, 4.2, 10.1, 14.3, 14.9, 19.1, 24.0, 28.7, 33.7, 38.5, 41.6 | 96.0 / 8 |
| MoveNet Lightning (ref) | 81.7 | 81.7 | 6 | 6 | 11.0, 14.5, 19.1, 23.7, 28.7, 33.5 | 11.0, 14.5, 19.1, 23.7, 28.7, 33.5 | — / 0 |

Reading:

- **Detected % matches.** Pi vs Mac mini with the same script differ by at most 1.2 points (heavy 93.4 vs 92.2, full 81.3 vs 80.5, lite 88.9 vs 89.7). The gap to the 12/10 figures (98.3 / 88.3 / 96.0) is most likely the denominator (whole clip here vs the exercise interval named in the 12/10 note; unproven, see above). It is not the Pi: the Mac mini with this script shows the same gap.
- **MoveNet is identical** on both machines (same detected %, same reps at the same times).
- **MediaPipe heavy finds the same six reps** at the same times (±0.3 s) on both machines. The Pi adds two extra counts at 11.6 s and 29.8 s, each about one second after a real rep: the simple counter flips across its 70°/140° thresholds on slightly different landmarks. full and lite also differ by one count each (Pi 11 vs 10, 12 vs 11). So MediaPipe's output on the Pi is close to, but not bit-identical with, the Mac mini's, although the model files are the same (presumably different CPU kernels; not checked). This counter is a sanity check only and is not robust to that; it says nothing about the product counter.
- With this counter, Lightning counts 6 on both machines, not the 12/10 "0 reps". The 12/10 counts came from a different script, so lite and Lightning stay reference-only as the ticket says.

#### Raw files

Raw data in `infer/raw/`:

| file | what |
|---|---|
| `2026-12-11_092820.csv`, `.vcgencmd.txt`, `.env.txt`, `.log` | run 2 — the tables below (file stamps are Pi local time, UTC+8; `run_ts` in the CSV is UTC) |
| `2026-12-11.csv`, `.vcgencmd.txt`, `.env.txt`, `.log` | run 1 — same matrix, used for the repeatability table |
| `2026-12-11.mac_parity.csv` | Mac mini, same script, whole `fixed_clip` — behaviour parity only (sanity table); its speed columns are **not** Pi evidence |

The three CSVs were written with CRLF line ends and converted to LF in review round 1. The content is otherwise byte-identical: the sha256 of the CR-stripped file is the same before and after.

The OpenCV build number is masked as `5.1.0.x` in the two env files and on this page. The full version string is identical to an entry in the private public-scan denylist. Masked in review round 2; nothing was reinstalled, and `cv2.__version__` is `5.1.0` in every CSV row.

In the two Pi CSVs the `host` column is a relabelled tag: the Pi's hostname was replaced with `pi5` in review round 1, and no other cell changed. The data is the same. New runs write `$GC_BENCH_HOST`, or a generic `<os>-<arch>` label, never the hostname. On a Pi 5, `run_all.sh` sets `pi5`.

### Step 2

TBD. Tables planned: upload path, live load at 15 fps, ≥ 10-minute soak.

## Conclusion

### Step 1, by the decision rules in Setup

| model | 4-core mean ms per video | slower | est. pose stage, 60 s clip @ 30 fps (1800 fr) | 60 s clip @ 60 fps, no cap (3600 fr) | info: @ 15 fps (900 fr) | 2-core fps per video | slower |
|---|---|---:|---:|---:|---:|---|---:|
| MediaPipe heavy | fixed_clip 153.18, ccby_curl_1 152.27 | 153.18 | 276 s | 551 s | 138 s | fixed_clip 6.60, ccby_curl_1 6.59 | 6.59 |
| MediaPipe full | fixed_clip 48.02, ccby_curl_1 41.56 | 48.02 | 86 s | 173 s | 43 s | fixed_clip 21.09, ccby_curl_1 24.19 | 21.09 |
| MoveNet Thunder | fixed_clip 59.07, ccby_curl_1 53.03 | 59.07 | 106 s | 213 s | 53 s | fixed_clip 12.54, ccby_curl_1 13.63 | 12.54 |
| MediaPipe lite (ref) | fixed_clip 31.89, ccby_curl_1 28.72 | 31.89 | 57 s | 115 s | 29 s | fixed_clip 31.61, ccby_curl_1 34.94 | 31.61 |
| MoveNet Lightning (ref) | fixed_clip 19.16, ccby_curl_1 19.08 | 19.16 | 34 s | 69 s | 17 s | fixed_clip 44.04, ccby_curl_1 44.01 | 44.01 |

The rule uses 1800 frames (a 60 s clip at 30 fps). The 60 fps column is what an uncapped 60 fps phone clip costs, because `gc analyze` runs every frame by default. The 15 fps column is information only.

| question | rule result | numbers |
|---|---|---|
| Upload mode model | **MediaPipe full**, only if the clip is ≤ 30 fps or the upload path caps sampling at 30 fps | heavy: 276 s > 90 s budget → no. full: 86 s ≤ 90 s → yes. A 60 fps clip with no cap: full ≈ 173 s, heavy ≈ 551 s, Thunder ≈ 213 s, so nothing fits. Whether to cap at 30 fps belongs to the ticket that owns the CLI and settings; reported to the lead. |
| Live mode model | **MediaPipe full** | 2 cores, slower video: heavy 6.6 fps (no), full 21.1 fps (holds ≥ 15). |
| Core count | MediaPipe: more than one core does not help; MoveNet (if used): 4 ORT threads | MediaPipe CPU 100–106 % and the same ms on 2 and 4 cores (heavy 152.4 vs 153.2 ms). Thunder: 79.7 → 58.9 ms (2 → 4 threads) on `fixed_clip`. |
| Does the Pi cope (step 1 only)? | full: yes on pure inference, with almost no margin in upload mode | 86 s vs 90 s is 4 s of margin before decode, tracking and counting are added. Step 2 decides. |

Caveats the lead should see:

1. **full's upload margin is tiny, and it assumes ≤ 30 fps.** The 86 s is a lower bound (inference only) for a 30 fps clip; at 60 fps with no cap it is ≈ 173 s (see the correction under Decision rules in Setup). Decoding a 1080×1920 clip, tracking and counting come on top, so step 2 may well put full over 90 s at 30 fps. Levers if it does (none measured here): sample at 15 fps (full ≈ 43 s, heavy ≈ 138 s by the same arithmetic), run several MediaPipe workers in parallel since one instance uses only one core, or host on the Mac mini.
2. **The rule picks full, but full is the model that miscounted the known clip.** Accuracy is out of scope for this ticket. Still, on `fixed_clip` (6 true reps) the simple counter gives full 11 on the Pi and 10 on the Mac mini, against 6 for Thunder and 6–8 for heavy, consistent with the 12/10 note (full 11). If the B block's real counter shows the same, the priority order heavy → full → Thunder may need Boss's review. This is one clip only.
   - Where full's extra counts are (Pi, sanity table in Numbers): four before the first real rep (2.9, 4.3, 4.7, 6.4 s) and one after the last (38.3 s). Inside the exercise part (about 10–34 s) full counts exactly six (10.5, 14.1, 19.0, 23.8, 28.7, 33.5 s), within 0.2 s of Thunder. So full's problem on this clip is counting before the set starts and after it ends, which points at the rep start/end boundaries (B block).
   - heavy is different: its two extra counts on the Pi (11.6 s, 29.8 s) fall inside the exercise part, about one second after a real rep, so they are double counts.
   - Downstream: if the product counter also counts outside the start/end boundaries, an upload report based on full could nearly double the count on a clip like this one (11 vs 6). The ticket that sets the default model should check that first.
3. **full's p95 jumps on `fixed_clip`** (68 ms vs 43 ms p50) but not on `ccby_curl_1` (41.8 vs 41.3). Detection is 69 % on that window of `fixed_clip` and 100 % on `ccby_curl_1`. A likely reason, not measured: MediaPipe re-runs its person detector when tracking is lost. Live mode will see the spikes on clips like that one.
4. The priority order and the sanity check rest on **one video with known reps** (`fixed_clip`).

Limits and what is not measured:

- Nothing in the step-1 matrix is TBD: all required rows (heavy, full, Thunder × 2/4 cores × 2 videos) and reference rows (lite, Lightning) were measured.
- Not measured here, on purpose: decode, tracking, counting, MCP, live input at 15 fps and the 10-minute soak (all step 2); accuracy (ROY-609 / ROY-610 / D2b); MediaPipe with several parallel workers.

Next: step 2 measures the product pipeline end to end on the Pi once its prerequisites are merged. The 30 fps cap question goes to the ticket that owns the CLI and settings.

### Step 2

TBD.
