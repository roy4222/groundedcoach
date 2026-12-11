# X4c_pi_pose: pose model speed on Raspberry Pi 5 (ROY-668)

> **The step 1 part of this page is pure inference.** It times only "RGB frame in → keypoints out". It does **not** include video decode, tracking, smoothing, rep counting or MCP, so it is **not** an end-to-end number. Step 2 is the product pipeline end to end (decode, pose, tracking, counting), plus a ≥ 10-minute soak through the local API (upload to report) and a 720p check.
>
> Format: `experiments/_template/RESULT.md`. Each section has a step 1 part and a step 2 part.

## Question

**Step 1 (pure inference).** Can a Raspberry Pi 5 run MediaPipe Pose Landmarker heavy and full, and MoveNet Thunder, fast enough for upload mode (pose stage of a 60 s clip within a proposed 90 s budget) and for live mode (≥ 15 fps)? The answer picks the upload model, the live model and the core count. lite and Lightning are reference rows. The decision rules are fixed in Setup, before the numbers.

**Step 2 (end to end).** The same questions through the product pipeline (`gc analyze` and the per-frame core `analysis.FrameProcessor`, product venv), plus live load at 15 fps and a ≥ 10-minute soak. The upload-path and live-load tables need only D2a1, D2a2 and D2b, which are merged. The soak runs the whole upload-to-report path through the local API (X4a step 2 and D1f, both merged). After PM's answer on the ticket (keep the Pi, shrink uploads to 720p), step 2 also compares a 720p copy of `fixed_clip` with the original (rule 7).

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

| Item | Value |
|---|---|
| machine | the same Raspberry Pi 5 Model B Rev 1.1 as step 1 (aarch64, 4 cores, 16 GB, `MemTotal` 16607600 kB). Host label `pi5`. Load average 0.48 0.84 0.43 at the start; the `loadavg before` column of each row is most likely the 1-minute tail of the previous run (15 s pause; it stays between 0.4 and 3.0). This session started nothing else on the Pi during the run; the Pi is shared with other sessions, and the load average is the only evidence we have for that. |
| network | n/a (everything local on the Pi; no transport, no WebRTC — that is X6a / X6c) |
| versions | Debian GNU/Linux 13 (trixie), kernel `6.18.34+rpt-rpi-2712`, `vcgencmd version` 2025/11/27. **Product venv** (Python 3.13.5, `uv sync --locked` from this repo's `uv.lock` by `deploy/pi/install.sh`): `mediapipe==1.3.0`, `onnxruntime==1.31.1`, `opencv-python-headless==5.0.0.x` (build number masked, same reason as step 1), `numpy==2.5.4`. Model files: the same five files as step 1 (sha256 first 16 identical, listed in `e2e/raw/2026-12-11_132034.env.txt`). |
| date | 2026-12-11; upload path 05:20–05:51 UTC, live load 05:51–06:36 UTC |
| commit | `29b59b5` (deployed with `deploy/pi/push.sh`; `.gc_commit` in the env file). Later commits change only the report tooling (`summarize.py`), the results page and the `GC_MODEL_DIR` default of `pi_bench.sh` in the deploy layout; the measured code path is unchanged. Acceptance-style re-run of one row: `f8f8cc3`. Merging main later (`338cfad`, with ROY-671) added one call to the per-frame core: per-rep metrics (`fill_from_history`) when a rep completes, not on every frame. The tables were measured before that merge. |
| soak and 720p runs | commit `56f0dcb` (main `9542ae9` merged in, with D1f and X4a step 2), deployed with `deploy/pi/push.sh` to the same X4c root (the previous `app/` was kept as `app.bak-20261211T123231Z`). Same Pi, OS, kernel and product venv versions as above (`e2e/raw/2026-12-11_203241.soak.env.txt`). 2026-12-11, soak 12:32:42–12:43:52 UTC, 720p 12:43:53–12:46:34 UTC, back to back (the 720p runs started on a warm Pi: load average 4.06 just after the soak). ffmpeg `7.1.4-0+deb13u1+rpt1` made the 720p copy. Started by the lead from the Mac mini: `ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/x4c-e2e/app && timeout 2400 bash experiments/X4c_pi_pose/e2e/run_soak.sh; …; timeout 1200 bash experiments/X4c_pi_pose/e2e/res720.sh; …'`, all exit codes 0. The raw files were printed with their sha256 on the Pi and rebuilt from that output; all 12 hashes match. |

Where it ran. ROY-658 owns `~/fitness_coach/gc-final/app/` (it was mid-install with a branch whose venv has no MediaPipe). So this run used its **own deploy root** `~/fitness_coach/gc-final/x4c-e2e/`, installed by the product installer: `GC_DEPLOY_ROOT='~/fitness_coach/gc-final/x4c-e2e' bash deploy/pi/push.sh` (layout `app/`, `.venv/`, as in `deploy/pi/INSTALL.md`). Its `models/` holds symbolic links to the step-1 files in `~/fitness_coach/gc-final/models/` (`mediapipe/pose_landmarker_{heavy,full,lite}.task`, `115T/`, `115L/`), so `GC_MODEL_DIR=<root>/models` has the layout the product expects. Nothing in ROY-658's `app/`, `.venv/` or the shared `models/`, `private/`, `.bench-venv/` was changed.

Command used, from the Mac mini (the second line is only the launcher: detached, 2-hour cap, 60 s wait for the load average to settle after the install):

```bash
ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/x4c-e2e/app && nohup setsid timeout 7200 bash -c "sleep 60; bash experiments/X4c_pi_pose/e2e/run_e2e.sh" > ../.tmp/x4c-e2e-full.out 2>&1 < /dev/null &'
```

`run_e2e.sh` runs, in order:

```bash
# upload path: 2 videos x 5 models x 2 core counts = 20 runs, 15 s pause between runs
GC_RUNS_DIR=<tmp> bash scripts/pi_bench.sh --videos "$GC_BENCH_VIDEOS" --exercise bicep_curl \
  --backends mediapipe:heavy,mediapipe:full,movenet:thunder,mediapipe:lite,movenet:lightning --cores 2,4
# live load: the same 20 combinations, 120 s each, 15 s pause between runs
timeout 300 env GC_POSE_MODEL= GC_POSE_BACKEND=<backend> GC_MEDIAPIPE_MODEL=<size>|GC_MOVENET_VARIANT=<variant> \
  GC_ORT_THREADS=<N> taskset -c 0-<N-1> ../.venv/bin/python experiments/X4c_pi_pose/e2e/live_load.py \
  --video <path> --label <alias> --exercise bicep_curl --fps 15 --seconds 120 --out raw/<stamp>.live.csv
```

Inputs: the same two clips as step 1 (`fixed_clip`, `ccby_curl_1`; table in step 1 Setup), read from the private `bench.env`. Only aliases and sha256 are written.

#### How to rerun (step 2)

- **One row** (acceptance item 6; MoveNet Thunder, all 4 cores, `fixed_clip`). Once ROY-658 step 2 is merged and deployed, from the shared `app/`; until then from `x4c-e2e/app`. `$GC_BENCH_VIDEO` is empty on the Pi side, so `pi_bench.sh` falls back to `private/bench.env`; in the deploy layout it uses `../.venv` and `GC_MODEL_DIR=<root>/models`. Compare `e2e_fps` with the `MoveNet Thunder`, 4-core row of `fixed_clip` (13.38):

  ```sh
  ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/app && GC_POSE_BACKEND=movenet bash scripts/pi_bench.sh --videos $GC_BENCH_VIDEO --exercise bicep_curl'
  ```

  The shared root needs the MediaPipe files under `models/mediapipe/` for MediaPipe rows (`scripts/fetch_pose_models.sh`, or links as above); the MoveNet row needs only `models/115T/`.
- **Whole matrix** (about 76 minutes): `ssh $GC_PI_SSH 'cd <deploy root>/app && bash experiments/X4c_pi_pose/e2e/run_e2e.sh'`. Knobs in the script header (`GC_E2E_PARTS=upload|live`, `GC_E2E_MODELS`, `GC_E2E_CORES`, `GC_LIVE_FPS`, `GC_LIVE_SECONDS`).
- **Tables on this page** from the raw files: `uv run python experiments/X4c_pi_pose/e2e/summarize.py experiments/X4c_pi_pose/e2e/raw/2026-12-11_132034`.
- **Soak** (rule 6, about 13 minutes): first deploy this branch to the X4c root (`GC_DEPLOY_ROOT='~/fitness_coach/gc-final/x4c-e2e' bash deploy/pi/push.sh`; the old `app/` is renamed, not deleted), then `ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/x4c-e2e/app && bash experiments/X4c_pi_pose/e2e/run_soak.sh'`. The script starts its own backend from that root on port 8081 (127.0.0.1 only) and stops only that one. It refuses to run if a backend of that root is already up, the port is taken or systemd manages the unit. It never touches the shared backend. Every raw file is printed with its sha256.
- **720p counts** (rule 7, about 4 minutes): `ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/x4c-e2e/app && bash experiments/X4c_pi_pose/e2e/res720.sh'`. The 720p copy goes to `<root>/private/x4c-res720/` (not in the repo) and is reused on later runs only when its recorded source sha256 and ffmpeg settings match (otherwise the old copy is renamed `.old-<stamp>` and a new one is made). The script says `adopt_720p` only when both parts of rule 7 hold.
- **Offline tests**: `uv run pytest tests/test_pi_probe.py -q` (new CSV fields, `/proc` readers, `--backends`/`--cores`/aliases, `--soak-min` against a real local API, process-tree CPU, `reps`); `uv run pytest experiments/X4c_pi_pose/e2e/ -q` (live load: feeder pacing, frame dropping, frames per rep, rule 2; `run_soak.sh` start → soak → stop with the real `deploy/pi` scripts; `res720.sh` copy, compare, reuse).

#### Method (step 2)

- **Upload path = `gc analyze`**, the product CLI, through `scripts/pi_bench.sh`: one process per video × model × core count, `--exercise bicep_curl --max-fps 30` (no effect here: both clips are ≤ 30 fps, so every frame is analysed). The backend is chosen only through settings (`GC_POSE_BACKEND`, `GC_MEDIAPIPE_MODEL`, `GC_MOVENET_VARIANT`; `GC_POSE_MODEL` set empty so an old `.env` value cannot override) — the "can `gc analyze` switch backend and size by settings" check of the ticket.
  - **e2e fps** = `session.perf.e2e_fps`: frames ÷ time from the first frame to the last, i.e. decode + pose + tracking/smoothing + features + counting. Model load and the session write are outside it; they are inside **process wall s** (whole `gc analyze` process, start to exit).
  - **pose ms** = the backend's own per-frame inference time (`session.perf.pose_ms_p50/p95`).
  - **est. 60 s clip** = 1800 ÷ e2e fps (rule 1). Arithmetic on a measured rate, not a measurement of a 60 s clip.
  - **cores N** = the whole process under `taskset -c 0-(N-1)` and `GC_ORT_THREADS=N` (MoveNet's ORT intra-op threads). The `threads` CSV column is the ORT thread count for MoveNet; MediaPipe has no thread option, so it is the number of cores the process may use (`Cpus_allowed_list`).
  - **CPU %** and **RSS MB**: read every 0.1 s from `/proc/<pid>/stat` (utime + stime of all threads) and `/proc/<pid>/status` (`VmHWM`) of the `gc analyze` process itself; CPU % = CPU seconds ÷ process wall time × 100 (100 = one core), so it includes import and model load.
  - Temperature and `get_throttled` before and after each run (raw lines in `.upload.vcgencmd.txt`).
- **Live load = `live_load.py`** on the per-frame core `analysis.FrameProcessor` (the core the upload path and live mode share; registered observers and gates are loaded as in `analyze_video` — none exist on main yet).
  - A feeder thread decodes the clip with the product's `iter_frames(max_fps=15)` and hands each frame over at its own clip time (looping the clip; stream time keeps increasing). The main thread takes the **newest** waiting frame and pushes it. A frame replaced before it was taken is **dropped**; nothing queues. 120 s, so 1800 frames offered.
  - The feeder decodes in the same process and on the same cores. It stands in for the live receiver's decode; transport is not included.
  - **latency** = handed over → `push` returned. **processed fps** = processed ÷ run time. **machine idle %** from `/proc/stat` over the run (all 4 cores; idle cores = idle % × 4) = what is left for the servers. **process CPU %** and **RSS** from `/proc/self`.
  - **frames/rep** = frames actually processed inside each counted rep's `[t_start, t_end]` (ROY-627's floor). **reps** is a sanity count only, not accuracy (`fixed_clip` loops about 2.8 times in 120 s, with 6 known reps per loop; `ccby_curl_1` about 3.4 times).
  - **feeder max lag** = how late the feeder handed a frame over at worst (it never fell behind: ≤ 43 ms).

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

Added 2026-12-11, after PM's answer on the ticket (option 1: keep the Pi, shrink uploads to 720p) and **before** the soak and the 720p runs below:

6. **Soak** (`e2e/run_soak.sh` → `scripts/pi_bench.sh --soak-min 10`). The Pi copes with continuous use if, over ≥ 10 minutes of back-to-back uploads of `fixed_clip` through the local API (upload to report), with a sample every 30 s:
   - every `get_throttled` sample is `0x0` (no under-voltage, no frequency cap, no throttling, now or since boot), and
   - every upload ends `done`.
   - The highest temperature is reported. It is not a pass/fail line of its own: the Pi 5 firmware starts capping the clock at 80 °C, and a cap shows up in `get_throttled`.
   - The table header lists the stations that were stubs or fallbacks (the jobs CSV records every tool call marked `stub` and the report's `meta.model`; the Pi has no OpenRouter key, so the language-model stations use their fallback). This table is about heat and throttling, not latency.
   - Failing: report which bit was set, or which upload failed and its error code.
7. **720p uploads** (`e2e/res720.sh`, PM 12/11). A copy of `fixed_clip` with its short side scaled to 720 (720×1280, same fps; ffmpeg, bicubic, libx264 crf 18) and the original both go through `gc analyze` with MediaPipe full on 4 cores. **Adopt 720p** if the counts differ by **≤ 1 rep** (PM's rule) **and** 1800 ÷ `e2e_fps` of the copy is ≤ 90 s (rule 1). Otherwise report to PM. The product's own transcode (D7a2) may use another scaler or encoder; this copy stands in for it.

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

All 40 runs (20 upload, 20 live) ended with exit code 0 and `status=ok`. `get_throttled` was `0x0` before and after every run; the hottest reading after a run was 61.5 °C (MoveNet Thunder, live, 4 cores). Each run lasts at most about 3.5 minutes, so this is **not** the soak.

Tables generated by `e2e/summarize.py` from the raw files (no hand edits).

#### Upload path — `fixed_clip` — 1080x1920, 30.00 fps, 1276 frames, 42.53 s, sha256 `63191d7b42913d969932821437d067adc89590e1de7788c62c7cbe5dce6b9d37`

| model | cores | threads | e2e fps | pose ms p50 | pose ms p95 | CPU % | RSS MB | process wall s | est. 60 s clip @ 30 fps (s) | temp °C before → after | get_throttled before → after | loadavg before |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| MediaPipe heavy | 2 | 2 | 6.27 | 151.252 | 155.34 | 107.1 | 442.0 | 205.49 | 287.1 | 47.7 → 53.8 | 0x0 → 0x0 | 0.44 0.83 0.43 |
| MediaPipe full | 2 | 2 | 18.34 | 41.663 | 66.214 | 120.4 | 379.8 | 71.53 | 98.1 | 51.0 → 54.9 | 0x0 → 0x0 | 0.99 1.04 0.71 |
| MoveNet Thunder | 2 | 2 | 10.46 | 70.061 | 70.458 | 174.6 | 282.2 | 123.1 | 172.1 | 51.0 → 58.2 | 0x0 → 0x0 | 1.06 1.13 0.81 |
| MediaPipe lite (ref) | 2 | 2 | 24.26 | 28.772 | 51.779 | 126.6 | 336.2 | 54.56 | 74.2 | 53.8 → 55.4 | 0x0 → 0x0 | 1.89 1.63 1.10 |
| MoveNet Lightning (ref) | 2 | 2 | 23.98 | 17.937 | 18.188 | 162.2 | 234.8 | 54.4 | 75.1 | 52.7 → 56.0 | 0x0 → 0x0 | 1.37 1.55 1.14 |
| MediaPipe heavy | 4 | 4 | 6.3 | 151.395 | 169.505 | 114.0 | 456.6 | 204.69 | 285.7 | 49.9 → 56.0 | 0x0 → 0x0 | 0.98 0.99 0.59 |
| MediaPipe full | 4 | 4 | 18.74 | 41.393 | 66.082 | 141.8 | 393.0 | 70.0 | 96.1 | 51.0 → 55.4 | 0x0 → 0x0 | 1.10 1.12 0.77 |
| MoveNet Thunder | 4 | 4 | 13.38 | 49.583 | 52.332 | 280.3 | 299.7 | 96.57 | 134.5 | 52.7 → 59.3 | 0x0 → 0x0 | 1.31 1.29 0.92 |
| MediaPipe lite (ref) | 4 | 4 | 25.03 | 28.597 | 52.049 | 155.4 | 348.4 | 52.88 | 71.9 | 52.7 → 56.5 | 0x0 → 0x0 | 1.38 1.57 1.11 |
| MoveNet Lightning (ref) | 4 | 4 | 25.95 | 14.626 | 18.933 | 229.3 | 250.3 | 50.36 | 69.4 | 52.1 → 59.3 | 0x0 → 0x0 | 1.26 1.50 1.15 |

#### Upload path — `ccby_curl_1` — 1280x720, 23.98 fps, 841 frames, 35.08 s, sha256 `a1e1e0db220f199240566e5601725c04fb85998d149aab4f547bb6c5556e9d5f`

| model | cores | threads | e2e fps | pose ms p50 | pose ms p95 | CPU % | RSS MB | process wall s | est. 60 s clip @ 30 fps (s) | temp °C before → after | get_throttled before → after | loadavg before |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| MediaPipe heavy | 2 | 2 | 6.54 | 151.313 | 152.201 | 102.7 | 399.7 | 130.41 | 275.2 | 52.7 → 57.1 | 0x0 → 0x0 | 1.42 1.56 1.20 |
| MediaPipe full | 2 | 2 | 22.21 | 41.047 | 41.72 | 108.8 | 315.7 | 39.82 | 81.0 | 52.7 → 55.4 | 0x0 → 0x0 | 0.89 1.21 1.14 |
| MoveNet Thunder | 2 | 2 | 12.86 | 69.717 | 70.112 | 181.4 | 220.9 | 66.53 | 140.0 | 52.1 → 57.6 | 0x0 → 0x0 | 0.81 1.12 1.12 |
| MediaPipe lite (ref) | 2 | 2 | 30.87 | 28.1 | 28.997 | 111.9 | 307.8 | 29.14 | 58.3 | 53.2 → 56.5 | 0x0 → 0x0 | 1.79 1.42 1.23 |
| MoveNet Lightning (ref) | 2 | 2 | 39.01 | 18.115 | 18.397 | 170.3 | 176.4 | 22.74 | 46.1 | 51.6 → 54.9 | 0x0 → 0x0 | 0.88 1.23 1.18 |
| MediaPipe heavy | 4 | 4 | 6.55 | 150.815 | 151.476 | 106.0 | 405.0 | 130.38 | 274.8 | 52.7 → 56.5 | 0x0 → 0x0 | 0.90 1.32 1.16 |
| MediaPipe full | 4 | 4 | 22.15 | 40.888 | 41.724 | 120.0 | 310.9 | 39.94 | 81.3 | 51.0 → 54.9 | 0x0 → 0x0 | 0.87 1.17 1.13 |
| MoveNet Thunder | 4 | 4 | 17.2 | 49.771 | 50.586 | 307.8 | 227.0 | 50.02 | 104.7 | 53.8 → 58.2 | 0x0 → 0x0 | 1.12 1.18 1.15 |
| MediaPipe lite (ref) | 4 | 4 | 30.75 | 27.979 | 28.437 | 127.6 | 303.2 | 29.28 | 58.5 | 51.6 → 53.8 | 0x0 → 0x0 | 1.21 1.33 1.21 |
| MoveNet Lightning (ref) | 4 | 4 | 43.39 | 14.528 | 18.897 | 258.7 | 178.8 | 20.54 | 41.5 | 49.9 → 56.5 | 0x0 → 0x0 | 0.94 1.21 1.18 |

#### Live load — `fixed_clip` — 1080x1920, 30.00 fps, 1276 frames, 42.53 s, sha256 `63191d7b42913d969932821437d067adc89590e1de7788c62c7cbe5dce6b9d37`; fed at 15.0 fps for 120.0 s

| model | cores | offered | processed | dropped (%) | processed fps | latency ms p50 / p95 | pose ms p50 / p95 | process CPU % | machine idle % (idle cores of 4) | RSS MB | temp °C before → after | get_throttled before → after | reps | frames/rep min / median | feeder max lag ms | holds (rule 2) |
|---|---:|---:|---:|---:|---:|---|---|---:|---|---:|---|---|---:|---|---:|---|
| MediaPipe heavy | 2 | 1800 | 737 | 1063 (59.06) | 6.13 | 201.6 / 240.0 | 163.802 / 184.844 | 136.3 | 66.1 (2.64) | 426.3 | 56.5 → 58.2 | 0x0 → 0x0 | 10 | 16 / 19.0 | 42.7 | no (drop 59.06 % > 1 %; 6.13 fps < 14.7) |
| MediaPipe full | 2 | 1800 | 1792 | 8 (0.44) | 14.92 | 55.4 / 94.6 | 51.403 / 79.002 | 115.8 | 71.2 (2.85) | 359.1 | 53.8 → 56.0 | 0x0 → 0x0 | 19 | 30 / 46 | 38.0 | yes |
| MoveNet Thunder | 2 | 1800 | 1088 | 712 (39.56) | 9.06 | 149.4 / 175.5 | 93.875 / 107.222 | 184.8 | 53.6 (2.14) | 259.3 | 53.2 → 58.7 | 0x0 → 0x0 | 14 | 23 / 26.5 | 36.2 | no (drop 39.56 % > 1 %; 9.06 fps < 14.7) |
| MediaPipe lite (ref) | 2 | 1800 | 1799 | 1 (0.06) | 14.96 | 40.9 / 60.5 | 37.586 / 57.905 | 98.1 | 76.0 (3.04) | 347.0 | 54.3 → 53.2 | 0x0 → 0x0 | 23 | 12 / 45 | 36.3 | no (min frames/rep 12 < 15) |
| MoveNet Lightning (ref) | 2 | 1800 | 1800 | 0 (0.0) | 15.0 | 40.3 / 47.2 | 26.791 / 30.851 | 117.1 | 70.9 (2.84) | 198.8 | 51.0 → 56.0 | 0x0 → 0x0 | 0 | TBD / TBD | 39.4 | yes |
| MediaPipe heavy | 4 | 1800 | 715 | 1085 (60.28) | 5.95 | 214.1 / 242.5 | 171.322 / 189.478 | 164.9 | 58.7 (2.35) | 440.8 | 54.9 → 57.1 | 0x0 → 0x0 | 11 | 16 / 19 | 35.6 | no (drop 60.28 % > 1 %; 5.95 fps < 14.7) |
| MediaPipe full | 4 | 1800 | 1790 | 10 (0.56) | 14.91 | 52.9 / 94.0 | 47.045 / 82.752 | 151.5 | 62.1 (2.48) | 370.5 | 52.1 → 56.5 | 0x0 → 0x0 | 19 | 30 / 46 | 41.3 | yes |
| MoveNet Thunder | 4 | 1800 | 1524 | 276 (15.33) | 12.7 | 123.4 / 152.3 | 62.158 / 72.543 | 301.2 | 24.2 (0.97) | 286.5 | 53.8 → 61.5 | 0x0 → 0x0 | 15 | 28 / 35 | 38.3 | no (drop 15.33 % > 1 %; 12.7 fps < 14.7) |
| MediaPipe lite (ref) | 4 | 1800 | 1799 | 1 (0.06) | 14.98 | 39.8 / 64.3 | 33.866 / 58.224 | 131.5 | 67.6 (2.7) | 354.9 | 53.8 → 55.4 | 0x0 → 0x0 | 23 | 12 / 45 | 39.5 | no (min frames/rep 12 < 15) |
| MoveNet Lightning (ref) | 4 | 1800 | 1800 | 0 (0.0) | 15.0 | 32.6 / 47.9 | 15.595 / 24.045 | 161.8 | 59.1 (2.36) | 214.1 | 52.1 → 56.5 | 0x0 → 0x0 | 0 | TBD / TBD | 40.5 | yes |

#### Live load — `ccby_curl_1` — 1280x720, 23.98 fps, 841 frames, 35.08 s, sha256 `a1e1e0db220f199240566e5601725c04fb85998d149aab4f547bb6c5556e9d5f`; fed at 15.0 fps for 120.0 s

| model | cores | offered | processed | dropped (%) | processed fps | latency ms p50 / p95 | pose ms p50 / p95 | process CPU % | machine idle % (idle cores of 4) | RSS MB | temp °C before → after | get_throttled before → after | reps | frames/rep min / median | feeder max lag ms | holds (rule 2) |
|---|---:|---:|---:|---:|---:|---|---|---:|---|---:|---|---|---:|---|---:|---|
| MediaPipe heavy | 2 | 1801 | 788 | 1013 (56.25) | 6.55 | 191.4 / 238.3 | 155.088 / 161.101 | 109.1 | 72.7 (2.91) | 378.0 | 53.2 → 56.0 | 0x0 → 0x0 | 30 | 17 / 19.0 | 11.4 | no (drop 56.25 % > 1 %; 6.55 fps < 14.7) |
| MediaPipe full | 2 | 1801 | 1801 | 0 (0.0) | 15.0 | 48.5 / 51.6 | 44.051 / 48.305 | 77.6 | 80.8 (3.23) | 310.9 | 53.2 → 56.0 | 0x0 → 0x0 | 34 | 35 / 39.0 | 11.9 | yes |
| MoveNet Thunder | 2 | 1801 | 1480 | 321 (17.82) | 12.32 | 112.7 / 157.5 | 75.103 / 80.597 | 182.9 | 54.1 (2.16) | 194.0 | 52.1 → 59.3 | 0x0 → 0x0 | 34 | 28 / 32.5 | 10.8 | no (drop 17.82 % > 1 %; 12.32 fps < 14.7) |
| MediaPipe lite (ref) | 2 | 1801 | 1801 | 0 (0.0) | 15.0 | 33.3 / 36.1 | 31.539 / 34.313 | 58.8 | 85.6 (3.42) | 299.0 | 54.9 → 53.2 | 0x0 → 0x0 | 34 | 37 / 41.0 | 11.3 | yes |
| MoveNet Lightning (ref) | 2 | 1801 | 1801 | 0 (0.0) | 15.01 | 26.3 / 30.8 | 21.214 / 24.937 | 73.0 | 81.5 (3.26) | 144.9 | 49.9 → 51.6 | 0x0 → 0x0 | 34 | 34 / 39.0 | 11.4 | yes |
| MediaPipe heavy | 4 | 1801 | 775 | 1026 (56.97) | 6.45 | 194.8 / 240.6 | 156.95 / 163.583 | 120.6 | 69.8 (2.79) | 385.0 | 53.2 → 55.4 | 0x0 → 0x0 | 30 | 16 / 18.0 | 14.1 | no (drop 56.97 % > 1 %; 6.45 fps < 14.7) |
| MediaPipe full | 4 | 1801 | 1801 | 0 (0.0) | 15.0 | 48.3 / 50.0 | 42.766 / 46.166 | 90.1 | 77.4 (3.1) | 318.1 | 52.1 → 54.3 | 0x0 → 0x0 | 34 | 35 / 39.0 | 14.3 | yes |
| MoveNet Thunder | 4 | 1801 | 1800 | 1 (0.06) | 14.99 | 62.8 / 78.4 | 50.196 / 57.832 | 276.0 | 30.6 (1.22) | 203.4 | 54.3 → 60.9 | 0x0 → 0x0 | 34 | 35 / 37.5 | 14.1 | yes |
| MediaPipe lite (ref) | 4 | 1801 | 1801 | 0 (0.0) | 15.0 | 32.4 / 38.6 | 29.596 / 35.564 | 71.2 | 82.3 (3.29) | 306.4 | 51.6 → 52.1 | 0x0 → 0x0 | 34 | 37 / 41.0 | 14.1 | yes |
| MoveNet Lightning (ref) | 4 | 1801 | 1801 | 0 (0.0) | 15.01 | 23.9 / 25.1 | 16.584 / 17.386 | 106.1 | 73.5 (2.94) | 153.4 | 49.9 → 50.5 | 0x0 → 0x0 | 34 | 34 / 39.0 | 15.0 | yes |

Soak and 720p: tables generated by `e2e/summarize.py` from `e2e/raw/2026-12-11_203241.soak*` and `e2e/raw/2026-12-11_204353.res720.*` (no hand edits). The soak's backend was started by `run_soak.sh` from the X4c root (orchestrator runner, MediaPipe full, `GC_API_OPEN=1`: no env file) and stopped by it afterwards; nothing else was started or stopped.

#### Soak — `fixed_clip` — 1080x1920, 30.00 fps, 1276 frames, 42.53 s, sha256 `63191d7b42913d969932821437d067adc89590e1de7788c62c7cbe5dce6b9d37`; uploaded back to back through the local API for 11.17 min, a sample every 30 s

Not real in this run: report `meta.model` = null in every upload (`null` = the fallback wrote the report: no OpenRouter key on the Pi); tool calls marked stub: none. The table is about heat and throttling, not latency.

| uploads | done | not done | samples | temp °C min / max | get_throttled seen | backend CPU % median (min–max) | backend RSS MB max | machine idle % median | holds (rule 6) |
|---:|---:|---:|---:|---|---|---|---:|---:|---|
| 9 | 9 | 0 | 24 | 51.0 / 58.2 | 0x0 | 150.0 (132.4–154.2) | 543.9 | 62.45 | yes |

Every sample (`backend CPU %` = CPU seconds of the backend process tree since the previous sample ÷ 30 s × 100, so 100 = one core; `procs` = processes in that tree):

| t (s) | UTC | temp °C | get_throttled | backend CPU % | backend RSS MB | procs | machine idle % | loadavg | uploads done | upload running |
|---:|---|---:|---|---:|---:|---:|---:|---|---:|---|
| 0.0 | 2026-12-11T12:32:42Z | 51.0 | 0x0 | TBD | 152.1 | 1 | 71.4 | 0.69 0.17 0.05 | 0 | TBD |
| 30.0 | 2026-12-11T12:33:12Z | 53.8 | 0x0 | 147.4 | 492.0 | 1 | 63.0 | 1.07 0.31 0.10 | 0 | 1 |
| 60.0 | 2026-12-11T12:33:42Z | 56.0 | 0x0 | 153.8 | 468.3 | 1 | 61.6 | 1.39 0.46 0.16 | 0 | 1 |
| 90.1 | 2026-12-11T12:34:12Z | 56.0 | 0x0 | 139.4 | 474.6 | 1 | 64.8 | 1.93 0.70 0.25 | 1 | 2 |
| 120.1 | 2026-12-11T12:34:42Z | 56.5 | 0x0 | 150.8 | 523.5 | 1 | 61.8 | 1.82 0.79 0.30 | 1 | 2 |
| 150.1 | 2026-12-11T12:35:12Z | 56.0 | 0x0 | 151.6 | 412.6 | 1 | 62.1 | 1.66 0.86 0.33 | 1 | 2 |
| 180.1 | 2026-12-11T12:35:42Z | 57.6 | 0x0 | 146.7 | 519.7 | 1 | 63.2 | 1.56 0.91 0.37 | 2 | 3 |
| 210.1 | 2026-12-11T12:36:12Z | 57.1 | 0x0 | 153.7 | 525.7 | 1 | 61.6 | 1.64 0.98 0.41 | 2 | 3 |
| 240.1 | 2026-12-11T12:36:42Z | 57.6 | 0x0 | 142.6 | 521.2 | 1 | 64.3 | 1.57 1.03 0.45 | 3 | 4 |
| 270.1 | 2026-12-11T12:37:12Z | 57.1 | 0x0 | 152.2 | 540.4 | 1 | 61.7 | 2.12 1.21 0.53 | 3 | 4 |
| 300.2 | 2026-12-11T12:37:42Z | 56.0 | 0x0 | 147.0 | 519.2 | 1 | 63.4 | 2.09 1.28 0.57 | 4 | 5 |
| 330.2 | 2026-12-11T12:38:12Z | 58.2 | 0x0 | 149.8 | 519.2 | 1 | 62.3 | 1.73 1.27 0.59 | 4 | 5 |
| 360.2 | 2026-12-11T12:38:42Z | 58.2 | 0x0 | 153.7 | 543.9 | 1 | 61.4 | 1.76 1.32 0.64 | 4 | 5 |
| 390.2 | 2026-12-11T12:39:12Z | 57.1 | 0x0 | 143.3 | 532.2 | 1 | 64.2 | 1.57 1.32 0.66 | 5 | 6 |
| 420.2 | 2026-12-11T12:39:42Z | 57.1 | 0x0 | 152.8 | 532.3 | 1 | 61.4 | 1.47 1.32 0.68 | 5 | 6 |
| 450.2 | 2026-12-11T12:40:12Z | 53.8 | 0x0 | 146.2 | 529.5 | 1 | 63.4 | 1.41 1.32 0.70 | 6 | 7 |
| 480.2 | 2026-12-11T12:40:42Z | 57.1 | 0x0 | 150.0 | 529.5 | 1 | 62.6 | 1.45 1.34 0.73 | 6 | 7 |
| 510.3 | 2026-12-11T12:41:12Z | 57.6 | 0x0 | 154.0 | 535.5 | 1 | 61.4 | 1.27 1.31 0.74 | 6 | 7 |
| 540.3 | 2026-12-11T12:41:42Z | 57.1 | 0x0 | 142.4 | 519.2 | 1 | 64.4 | 1.78 1.42 0.80 | 7 | 8 |
| 570.3 | 2026-12-11T12:42:12Z | 57.6 | 0x0 | 153.2 | 519.2 | 1 | 61.8 | 1.96 1.49 0.84 | 7 | 8 |
| 600.3 | 2026-12-11T12:42:42Z | 57.6 | 0x0 | 145.7 | 521.6 | 1 | 63.6 | 1.58 1.45 0.85 | 8 | 9 |
| 630.3 | 2026-12-11T12:43:12Z | 58.2 | 0x0 | 150.1 | 522.1 | 1 | 62.3 | 1.90 1.53 0.90 | 8 | 9 |
| 660.4 | 2026-12-11T12:43:42Z | 58.2 | 0x0 | 154.2 | 522.1 | 1 | 61.5 | 1.55 1.48 0.90 | 8 | 9 |
| 670.1 | 2026-12-11T12:43:52Z | 55.4 | 0x0 | 132.4 | 471.0 | 1 | 66.7 | 1.46 1.46 0.90 | 9 | TBD |

Every upload (stage times from the job status; `vision` contains `pose`):

| upload | start s | wall s | state | total ms | vision ms | pose ms | count ms | pose model | reps | report meta.model | stub calls |
|---:|---:|---:|---|---:|---:|---:|---:|---|---:|---|---|
| 1 | 0.0 | 76.2 | done | 74404 | 73534 | 58540 | 503 | mediapipe_full | 5 | null | none |
| 2 | 76.2 | 74.4 | done | 73895 | 73608 | 58942 | 502 | mediapipe_full | 5 | null | none |
| 3 | 150.6 | 74.2 | done | 73030 | 72730 | 58410 | 504 | mediapipe_full | 5 | null | none |
| 4 | 224.8 | 74.2 | done | 73407 | 73093 | 58758 | 503 | mediapipe_full | 5 | null | none |
| 5 | 299.0 | 74.2 | done | 73361 | 73056 | 58711 | 504 | mediapipe_full | 5 | null | none |
| 6 | 373.2 | 74.2 | done | 73217 | 72948 | 58598 | 504 | mediapipe_full | 5 | null | none |
| 7 | 447.4 | 74.2 | done | 73186 | 72908 | 58579 | 503 | mediapipe_full | 5 | null | none |
| 8 | 521.7 | 74.2 | done | 73220 | 72871 | 58500 | 502 | mediapipe_full | 5 | null | none |
| 9 | 595.9 | 74.2 | done | 73341 | 73074 | 58698 | 508 | mediapipe_full | 5 | null | none |

#### 720p uploads (rule 7)

- `fixed_clip` — 1080x1920, 30.00 fps, 1276 frames, 42.53 s, sha256 `63191d7b42913d969932821437d067adc89590e1de7788c62c7cbe5dce6b9d37`
- `fixed_clip_720p` — 720x1280, 30.00 fps, 1276 frames, 42.53 s, sha256 `e81d678a3b192a4cdd4dd744b0778bb19b4c07c30a7a8abfba25af73995766c6`

| video | model | cores | e2e fps | pose ms p50 / p95 | CPU % | RSS MB | process wall s | reps | est. 60 s clip @ 30 fps (s) | temp °C before → after | get_throttled | loadavg before |
|---|---|---:|---:|---|---:|---:|---:|---:|---:|---|---|---|
| `fixed_clip` | MediaPipe full | 4 | 17.47 | 41.607 / 66.542 | 150.0 | 442.9 | 75.24 | 5 | 103.0 | 58.7 → 54.9 | 0x0 | 4.06 2.06 1.12 |
| `fixed_clip_720p` | MediaPipe full | 4 | 20.18 | 41.328 / 65.719 | 128.9 | 391.9 | 65.44 | 4 | 89.2 | 54.3 → 56.0 | 0x0 | 2.41 1.98 1.16 |

| model | reps original | reps 720p | difference | est. 60 s clip @ 720p (s) | adopt 720p (rule 7) |
|---|---:|---:|---:|---:|---|
| MediaPipe full | 5 | 4 | -1 | 89.2 | yes |

#### Raw files

Raw data in `e2e/raw/` (file stamp = Pi local time, UTC+8; times inside are UTC):

| file | what |
|---|---|
| `2026-12-11_132034.upload.csv` | upload path, one row per `gc analyze` run (`pi_probe.BENCH_FIELDS`) |
| `2026-12-11_132034.upload.proc.jsonl` | per run: requested cores, load average before, `get_throttled` before, process wall s, CPU %, RSS, cores seen in `/proc` |
| `2026-12-11_132034.upload.vcgencmd.txt` | raw `vcgencmd measure_temp` / `get_throttled` lines before and after each upload run |
| `2026-12-11_132034.live.csv` | live load, one row per run (`live_load.LIVE_FIELDS`; temperature and `get_throttled` before/after are columns) |
| `2026-12-11_132034.videos.txt` | alias, sha256, resolution, fps, frames, length of each clip |
| `2026-12-11_132034.env.txt` | machine, OS, product venv versions, model sha256, knobs |
| `2026-12-11_132034.log` | runner log (`run:` and `live:` summary lines); library chatter stayed on the Pi in a git-ignored `.stderr.txt` |
| `2026-12-11_203241.soak.csv` | soak: one row per 30 s sample (`pi_probe.SOAK_SAMPLE_FIELDS`) |
| `2026-12-11_203241.soak_jobs.csv` | soak: one row per upload (`pi_probe.SOAK_JOB_FIELDS`: state, stage times, pose model, reps, report `meta.model`, stub calls) |
| `2026-12-11_203241.soak.vcgencmd.txt` | soak: raw `measure_temp` / `get_throttled` line of every sample |
| `2026-12-11_203241.soak.videos.txt`, `.soak.env.txt`, `.soak.log` | soak: clip alias and sha256; machine, OS, product venv versions; summary lines |
| `2026-12-11_204353.res720.csv`, `.res720.proc.jsonl` | 720p check: `pi_bench.sh` rows (original and copy) and per-run reps, wall time, load average |
| `2026-12-11_204353.res720.vcgencmd.txt`, `.res720.videos.txt`, `.res720.env.txt`, `.res720.log` | 720p check: raw `vcgencmd` lines; both clips' sha256 and size; ffmpeg version and settings; summary lines |

#### Re-run of one row (acceptance item 6, by the implementer)

From `x4c-e2e/app` at `f8f8cc3` (the shared `app/` still belonged to ROY-658), 2026-12-11 06:37 UTC:

```
$ ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/x4c-e2e/app && GC_POSE_BACKEND=movenet bash scripts/pi_bench.sh --videos $GC_BENCH_VIDEO --exercise bicep_curl 2>/dev/null; echo "rc=$?"'
run: video=fixed_clip backend=movenet variant=thunder threads=4 e2e_fps=13.45 pose_ms_p50=49.57 pose_ms_p95=51.236 cpu_pct=282.2 rss_mb=300.1 temp_before=47.7 temp_after=57.6 throttled=0x0
…（截）
rc=0
```

13.45 vs 13.38 in the table: +0.5 %.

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

### Step 2, by the decision rules in Setup

Rule checks, generated by `e2e/summarize.py` from the same raw files:

Upload (rule 1): 4-core rows, slower video → 1800 ÷ e2e fps.

| model | e2e fps per video (4 cores) | slower | est. 60 s clip (s) | ≤ 90 s? |
|---|---|---:|---:|---|
| MediaPipe heavy | fixed_clip 6.3, ccby_curl_1 6.55 | 6.3 | 285.7 | no |
| MediaPipe full | fixed_clip 18.74, ccby_curl_1 22.15 | 18.74 | 96.1 | no |
| MoveNet Thunder | fixed_clip 13.38, ccby_curl_1 17.2 | 13.38 | 134.5 | no |
| MediaPipe lite (ref) | fixed_clip 25.03, ccby_curl_1 30.75 | 25.03 | 71.9 | yes |
| MoveNet Lightning (ref) | fixed_clip 25.95, ccby_curl_1 43.39 | 25.95 | 69.4 | yes |

Live (rule 2): holds on both videos?

| model | cores | holds on every video |
|---|---:|---|
| MediaPipe heavy | 2 | no: fixed_clip drop 59.06 % > 1 %; 6.13 fps < 14.7; ccby_curl_1 drop 56.25 % > 1 %; 6.55 fps < 14.7 |
| MediaPipe heavy | 4 | no: fixed_clip drop 60.28 % > 1 %; 5.95 fps < 14.7; ccby_curl_1 drop 56.97 % > 1 %; 6.45 fps < 14.7 |
| MediaPipe full | 2 | yes |
| MediaPipe full | 4 | yes |
| MoveNet Thunder | 2 | no: fixed_clip drop 39.56 % > 1 %; 9.06 fps < 14.7; ccby_curl_1 drop 17.82 % > 1 %; 12.32 fps < 14.7 |
| MoveNet Thunder | 4 | no: fixed_clip drop 15.33 % > 1 %; 12.7 fps < 14.7 |
| MediaPipe lite (ref) | 2 | no: fixed_clip min frames/rep 12 < 15 |
| MediaPipe lite (ref) | 4 | no: fixed_clip min frames/rep 12 < 15 |
| MoveNet Lightning (ref) | 2 | yes |
| MoveNet Lightning (ref) | 4 | yes |

| question | rule result | numbers |
|---|---|---|
| Upload mode model (rule 1) | **None of heavy, full, Thunder fits 90 s** for a 60 s clip like `fixed_clip` (1080×1920, 30 fps). By the rule the Pi does not cope in upload mode; reported to the lead and asked on the ticket. | Slower clip, 4 cores: full 96.1 s, Thunder 134.5 s, heavy 285.7 s. full misses by 6 s. On the 720p clip `ccby_curl_1` full fits (81.3 s); the 720p copy of `fixed_clip` fits by 0.8 s (89.2 s, rule 7). The whole `gc analyze` process adds about 2 s for import and model load (full, `fixed_clip`: 70.0 s wall vs 1276 ÷ 18.74 = 68.1 s of frames). |
| Live mode model (rule 2) | **MediaPipe full** at 15 fps, 2 cores | heavy fails (≈ 57–60 % dropped, ≈ 6 fps). full holds on both clips: dropped 8 of 1800 (0.44 %) and 0 of 1801, 14.92 / 15.0 fps, latency p50 55 / 49 ms, p95 95 / 52 ms, fewest frames in a counted rep 30 / 35 (floor 15). The 10 fps fallback is not needed. |
| Core count (rule 3) | Live: **2 cores** for full. Upload: core count does not matter for MediaPipe; MoveNet wants 4. | Live full with 4 cores is no better (0.56 % dropped on `fixed_clip`). Upload full 18.34 → 18.74 e2e fps (2 → 4 cores), heavy 6.27 → 6.30; Thunder 10.46 → 13.38. |
| Does the Pi cope? (rule 4) | **Live: yes. Upload: no** for 1080p 30 fps clips within 90 s; **yes at 720p** (rule 7). No throttling. | While full runs live on 2 cores, 2.85 (`fixed_clip`) / 3.23 (`ccby_curl_1`) of the 4 cores stay idle for transport and the servers. `get_throttled` `0x0` in all 40 runs; at most 61.5 °C. |
| Soak (rule 6) | **Holds.** | 11.17 minutes, 9 uploads of `fixed_clip` back to back, all `done`; `get_throttled` `0x0` in all 24 samples; 51.0 → at most 58.2 °C. Uploads 2–9 took 74.2–74.4 s from upload to report (the first 76.2 s), so there was no slowdown over the run. |
| 720p uploads (rule 7, PM 12/11) | **Adopt 720p** (MediaPipe full, 4 cores). | Reps: 5 at 1080×1920, 4 at 720×1280 (difference 1, the most PM allows). 60 s clip at 720p: 1800 ÷ 20.18 = 89.2 s ≤ 90 s. |

What the lead should see:

1. **Upload is over budget on the Pi, but only just, and the budget is a proposal.** Step 1 predicted 86 s from inference alone; end to end the 1080×1920 clip costs 96 s (decode and counting add about 10 s). Levers, none measured here: cap upload sampling at 15 fps (pose work halves; every frame is still decoded); keep uploads at 720p (`ccby_curl_1`, filmed at 720p, measured 81 s; the 720p copy of `fixed_clip` 89.2 s, rule 7 below); or run upload analysis on the Mac mini. Which one is a product decision for the ticket that owns settings / hosting (asked on ROY-668). If Boss keeps 90 s and the Pi, Thunder is no fallback: it is slower than full end to end.
2. **full's live margin on `fixed_clip` is small.** Its per-frame time rises from 41 ms (upload) to 51 ms p50 / 79 ms p95 in live, most likely because decode shares the same 2 cores; frames slower than 66.7 ms (one frame interval at 15 fps; p95 is 79 ms) are the likely cause of the 0.44 % drops (not traced frame by frame). On `ccby_curl_1` (720p) nothing was dropped. Transport and the real WebRTC decoder are not in this test (X6a / X6c).
3. **The 15-frames-per-rep floor (ROY-627) is met with room** by full (≥ 30). It is not a reason to pick anything here. lite (reference) fails it on `fixed_clip` with a 12-frame rep (lite counted 23 reps where about 17 are known); MoveNet Lightning (reference) counted no rep at all on `fixed_clip`, as in the 12/10 note.
4. Rep counts in the live runs are sanity only. full counted 19 in about 2.8 loops of `fixed_clip` (6 known reps per loop, so about 17), in line with step 1's note that full adds counts outside the set.
5. **The soak says heat is no problem; it is not a latency result.** 58.2 °C at most after 11 minutes of continuous uploads, with the backend using about 1.5 cores and the machine about 62 % idle. The language-model stations ran their fallback (no OpenRouter key on the Pi: report `meta.model` null), so a real model call would add network wait, not Pi CPU. For information only (latency per stage is X7b's table): at 1080×1920 one upload of the 42.5 s clip took about 74.2 s end to end, about 105 s for a 60 s clip by proportion, inside the 120 s upload-to-report proposal in the ticket. That is arithmetic, not a measured 60 s clip.
6. **720p passes rule 7 with no room to spare on either test.**
   - **Count.** 4 against 5 is exactly the one-rep difference PM allows. Both counts are below the 6 reps the ticket notes for `fixed_clip` (an eyeball count, still to be confirmed by a person), so on this clip 720p moves the count one rep further from that number. One clip only; accuracy is out of scope here.
   - **Time.** 89.2 s is 0.8 s under the budget. These two runs started on a Pi that was still warm from the soak (load average 4.06 and 2.41 before them). The 1080p row here is 6.8 % slower than the quieter step-2 table (17.47 vs 18.74 e2e fps), so 89.2 s is more likely pessimistic than optimistic. It was not re-run on a cold Pi.
   - **Transcode.** The copy was made by ffmpeg with the settings in Setup. D7a2 (`ingest/normalize.py`, merged into main after these runs) scales the same way: short side 720, ffmpeg `scale` (default bicubic), libx264 `veryfast`, yuv420p, no audio. It uses crf 23 where this copy used 18. Its transcode time on upload is not in the 89.2 s. The soak ran on `56f0dcb`, before D7a2 was merged, so its uploads went through at 1080×1920 without a transcode.
7. Not measured here: transport, sampling caps, the Mac mini as host, several MediaPipe workers in parallel, a 720p clip filmed at 720p (this one was scaled down from 1080p).

Next: the product defaults (scale uploads to 720p, MediaPipe full for upload and live, 2 cores for live) belong to the tickets that own ingest and settings; reported to the lead.
