<p align="center">
  <img src="docs/readme/coach-g.gif" alt="Coach G, the GroundedCoach mascot, blinking, looking around, jumping and shaking his head" width="220">
</p>

<h1 align="center">GroundedCoach</h1>

<p align="center">
  <b>A free AI fitness coach whose advice is grounded.</b><br>
  The browser tracks your skeleton and counts reps live. When the set ends, an MCP multi-agent pipeline writes the feedback, and <b>every sentence is checked against cited rules before you see it</b>.
</p>

<p align="center">
  <a href="https://youtu.be/_QfYY-fNc3k">Demo video (1 min)</a> ·
  <a href="https://groundedcoach-demo.roy422roy.workers.dev">Offline demo site</a> ·
  <a href="VERIFICATION_LOG.md">Verification log</a> ·
  <a href="LICENSE">MIT license</a> ·
  <a href="README.zh.md">中文 README</a>
</p>

Final project for *AI Language Model System Integration* (115-1), Dept. of Information Management, Fu Jen Catholic University. **Group 03.**

[![GroundedCoach · System Demo (English) — click to watch on YouTube](docs/readme/demo-thumbnail.jpg)](https://youtu.be/_QfYY-fNc3k)

> The video is unlisted on YouTube: anyone with the link can watch it.
> The offline demo site is a static copy of the original GroundedCoach website. Parts that need a network connection or a paid model use built-in sample data, so it keeps working after the backend is turned off. In live mode, it plays the built-in sample workout video.

## What is this?

Beginners in the gym run into three problems:

- They can't tell what is wrong with their form, and bad form leads to injury.
- Generic AI coaches make things up: they invent standards or describe body parts the camera can't see.
- Personal trainers are expensive, and not everyone can afford one.

GroundedCoach's answer:

- **Live mode** (`/live`): a phone or laptop camera films your set. MediaPipe runs in the browser to draw the skeleton, measure joint angles, count reps, and score every rep. When the set ends it is sent to the AI coach automatically.
- **Upload mode** (`/upload`): pick an exercise, then pick a video of one set and analysis starts. Progress shows on the same page, and the report opens when it is ready.
- **Every sentence has a basis**: the rules come from ACE, NASM, and NSCA ([`docs/standards/`](docs/standards/)). The Coach may only use measurements and rules it looked up. The Verifier checks each sentence; if one fails it is rewritten once, and if it still fails it is replaced by a fixed "can't tell" sentence.
- **Five exercises, each with a 3D demo**: dumbbell biceps curl, shoulder press, lateral raise, goblet squat, and row.
- Mobile-first, with English and Chinese UI.

## Meet Coach G

**Coach G** is the AI coach's face. All feedback is "spoken" from his speech bubble. He is a flat round ball (`#0f766e`) with a lime headband (`#a3e635`) and a lightning mark, two ribbon tails on the right, and capsule eyes. He is drawn as flat SVG, the same design as in the app, and he really moves:

- **Idle**: floats up and down, sways a little, and blinks at random.
- **Looking**: his eyes follow your cursor, or the person in the live video; on a phone he looks around by himself.
- **Good rep**: he jumps, his eyes become happy arcs, he blushes, and sparks fly.
- **Bad rep**: he shakes his head and frowns.
- **Poked**: he is startled and his eyes grow big. **Resting**: half-closed eyes and a few "z".
- With `prefers-reduced-motion` on, he stops floating, jumping and shaking, and only keeps the expression and the gaze.

| normal | happy | wink | surprised | stern | sleepy |
| :---: | :---: | :---: | :---: | :---: | :---: |
| <img src="docs/readme/coach-g/coach_g_normal.svg" width="90" alt="Coach G, normal"> | <img src="docs/readme/coach-g/coach_g_happy.svg" width="90" alt="Coach G, happy"> | <img src="docs/readme/coach-g/coach_g_wink.svg" width="90" alt="Coach G, wink"> | <img src="docs/readme/coach-g/coach_g_surprised.svg" width="90" alt="Coach G, surprised"> | <img src="docs/readme/coach-g/coach_g_stern.svg" width="90" alt="Coach G, stern"> | <img src="docs/readme/coach-g/coach_g_sleepy.svg" width="90" alt="Coach G, sleepy"> |

## Screens

Desktop, 1600×798 (English UI). Taken from the recorded demo of the real system running on a sample video ("Bicep Curl Dumbbell" by David Kimmerle, CC BY). Coach G is the avatar above the score on the right-hand panel.

### Overview and exercise library

| Overview | Exercise library |
| --- | --- |
| ![Overview page: start a set, camera or sample video](docs/readme/en/02-overview.jpg) | ![Exercise library: five exercises, each with a 3D demo figure](docs/readme/en/03-exercises.jpg) |
| Start a live set from the camera or from a sample video. | Five exercises with 3D demo figures, camera angle, and common mistakes; go straight to live or upload. |

### Live mode

| Sample video ready | Live skeleton and per-rep scores |
| --- | --- |
| ![Live page before the sample video starts](docs/readme/en/04-live-sample-start.jpg) | ![Live page: browser skeleton, per-rep score cards, elbow-angle curve](docs/readme/en/05-live-playing.jpg) |
| The live page with the 3D reference figure ("Standard form") and the sample-video mode. | The skeleton drawn in the browser, a card for every rep, and the elbow angle. Scores before the check are labelled "live estimate (not checked)". |

![Verdict: Coach G says "10 reps counted; Eccentric fast on all 10" and the rest timer starts](docs/readme/en/06-verdict.jpg)

*When the set ends, Coach G speaks the verdict from his bubble and the rest timer starts.*

### Report

| Report with replay | Per-rep replay |
| --- | --- |
| ![Report: score, AI coach summary, done well and to fix](docs/readme/en/07-report.jpg) | ![Replay the set rep by rep with skeleton and joint numbers](docs/readme/en/08-replay-per-rep.jpg) |
| Score, the coach's summary, "Done well" and "To fix" with a picture for every point. | Replay at 0.25×, 0.5× or 1× with the skeleton and joint numbers switched on. |

![Advanced: check pass rate, every AI coach sentence marked Verified or Blocked by check](docs/readme/en/09-advanced-verifier.jpg)

*Advanced view: the check pass rate, and every AI coach sentence marked **Verified** or **Blocked by check** (blocked sentences are struck through).*

### Agent pipeline log and history

![AI log: one analysis, every MCP call, with timings, model and cost](docs/readme/en/10-agent-flow.jpg)

*AI log: one uploaded set, from Vision to Verifier. 25 MCP calls, 0 failed, 11.6 s end to end, about US$0.0004 of model cost. Every row is one line of `runs/mcp_audit.jsonl`.*

| History |
| --- |
| ![History: sets saved on this device](docs/readme/en/11-history.jpg) |

### Chinese UI and the upload page

The UI is bilingual. These two screenshots are the Chinese UI (live page on the real backend, and the upload page with mock data); the rest of this section is English.

| Live page (Chinese UI) | Upload page (Chinese UI, mock data) |
| --- | --- |
| ![Live page, Chinese UI](docs/readme/live.png) | ![Upload page: pick a video, progress on the same page](docs/readme/upload.png) |

Re-shoot the mock screens: `node docs/readme/shoot.mjs exercises upload`.

## Architecture

![GroundedCoach MCP & System 2 Architecture](docs/architecture.png)

High-resolution diagram matching the A3 poster (v2). [vector SVG](docs/architecture.svg).

```mermaid
flowchart TB
  subgraph EDGE["Edge (on device)"]
    CAM["Laptop / phone camera<br/>MediaPipe in the browser (WASM + GPU)<br/>skeleton, rep count, live cues"]
    PI["Raspberry Pi 5<br/>MediaPipe full"]
  end

  subgraph MAC["Mac mini server: MCP client + MCP servers"]
    API["REST API (Starlette)"]
    subgraph AGENTS["MCP client / multi-agent"]
      ORCH["Orchestrator<br/>calls MCP station by station"] --> JUDGE["Judge agent<br/>judges each rep"]
      JUDGE --> COACH["Coach agent<br/>writes advice from looked-up facts only"]
      COACH --> VER["Verifier agent<br/>checks each sentence against the rules"]
    end
    VER -->|passed| KEEP["Keep the sentence"]
    VER -->|failed| RW["Rewrite once<br/>if it still fails, use the fixed 'can't tell' sentence"]
    MCP["Main MCP server (FastMCP)<br/>7 namespaces: vision, standards, judge,<br/>verifier, profile, session, coach"]
    AUDIT[("runs/mcp_audit.jsonl<br/>one row per call")]
  end

  OR["OpenRouter API<br/>Judge: google/gemini-decision-1<br/>Coach: qwen/qwen4-35b-a3b<br/>Fallback / System 1: deepseek/deepseek-v4.1-flash-1017"]

  CAM -->|video of one set| API
  PI <-->|REST API| API
  API --> ORCH
  AGENTS <-->|MCP calls| MCP
  MCP --> AUDIT
  JUDGE -->|keyframes| OR
  COACH -->|facts| OR
```

From one set video to a report, in six steps:

| Step | What happens |
| --- | --- |
| 1. Skeleton and rep count | Compute angles, tempo, and speed, and cut out each rep (`vision`) |
| 2. Profile and standards | Read the user's background and the exercise rules (`profile`, `standards`) |
| 3. Judge | Ask the decision model about each rep's keyframes (`judge`) |
| 4. Coach | Write advice using only the facts looked up above (the `coach` prompts) |
| 5. Verifier | Check every sentence against the rules (`verifier`) |
| 6. Rewrite or keep | Passed sentences are kept; failed ones are rewritten once, then replaced by a fixed "can't tell" sentence |

The stations are in [`src/groundedcoach/agents/stations/`](src/groundedcoach/agents/stations/). Default models are in [`src/groundedcoach/llm/settings.py`](src/groundedcoach/llm/settings.py) (Coach, fallback) and [`src/groundedcoach/judge/providers/openrouter.py`](src/groundedcoach/judge/providers/openrouter.py) (Judge).

## The 7 MCP servers

Seven sub-servers are mounted as namespaces on one main MCP server. Names follow [`contracts/mcp/*.json`](contracts/mcp/) (naming table: [`contracts/mcp/README.md`](contracts/mcp/README.md)).

- Every tool is marked read-only or write. If a tool isn't marked, the main server refuses to start ([`src/groundedcoach/mcp/guards.py`](src/groundedcoach/mcp/guards.py)). The Coach and the Verifier can only call read-only tools.
- Every tool, resource, and prompt call writes one row to `runs/mcp_audit.jsonl` ([`src/groundedcoach/mcp/middleware/audit.py`](src/groundedcoach/mcp/middleware/audit.py)). Image arguments are not logged.

| Namespace | In one line | Tools, resources, prompts |
| --- | --- | --- |
| `vision` | Skeleton, rep counting, rep segmentation, keyframe picking | write: `vision_analyze_set`<br>read-only: `vision_get_keyframes`<br>read-only: `vision_dumbbell_track` (deferred) |
| `standards` | Exercise rules, questions, and sources; all read-only, all with a source | no tools<br>resource: `gc://standards/rules/{exercise}`<br>resource: `gc://standards/questions/{exercise}`<br>resource: `gc://standards/sources/{exercise}` |
| `judge` | One rep's keyframes → the decision model's probability for each option | read-only: `judge_ask_rep`<br>read-only: `judge_classify_rep` (deferred) |
| `verifier` | Check each coaching claim; rewrite once if it fails | read-only: `verifier_check_claim`<br>prompt: `verifier_rewrite` |
| `profile` | User background (level, injuries, height, weight) and the policy derived from it; background never changes the rule thresholds | read-only: `profile_get`<br>write: `profile_save`<br>read-only: `profile_get_policy`<br>resource: `user://profile/{user_id}` |
| `session` | Results, reports, history, weekly stats, rest advice | read-only: `session_get_session`<br>read-only: `session_get_rep_table`<br>read-only: `session_list`<br>read-only: `session_get_report`<br>write: `session_save_report`<br>read-only: `session_weekly_stats`<br>read-only: `session_rest_advice` |
| `coach` | Prompts for the four report sections and the next-set tip; numbers, rule IDs, and rest seconds are filled in by code, and the model only writes the sentences | no tools<br>prompt: `coach_report`<br>prompt: `coach_next_tip` |

## KPIs

| Metric | Value | Source |
| --- | --- | --- |
| Advice grounding rate | TBD | No full-session measurement is in the repo. Fixture checks are in [VERIFICATION_LOG.md](VERIFICATION_LOG.md): `grounding 1/1 = 100.0%` and `grounding 0/1 = 0.0%` (`tests/verifier/test_grounding.py`). A live-session capture is still pending. |
| Pi 5 pose speed | 21.1 fps | [`experiments/X4c_pi_pose/RESULT.md`](experiments/X4c_pi_pose/RESULT.md): Step 1 speed table, `MediaPipe full`, 2 cores, 21.09 fps; "Live mode model" in the Conclusion |
| Rep-count MAE | 1.00 reps/set | [`experiments/D2b2_pose_backend_compare/RESULT.md`](experiments/D2b2_pose_backend_compare/RESULT.md): answer table, `mediapipe_full` MAE 1.00 |

The grounding rate stays TBD until a full session report is measured. [VERIFICATION_LOG.md](VERIFICATION_LOG.md) records the System 1 failures, the verifier verdicts, and the fixture command output above. It does not substitute a live-session rate.

How each one is measured:

- **Advice grounding rate**: among the form and tempo sentences in the report's `to_fix` and `did_well` sections, the share that carry a rule ID or a model probability and have evidence. Compute it with `uv run python -m groundedcoach.verifier.grounding <report file>` ([`src/groundedcoach/verifier/grounding.py`](src/groundedcoach/verifier/grounding.py)). The cases and the fixture runs are written up in [VERIFICATION_LOG.md](VERIFICATION_LOG.md).
- **Pi 5 pose speed**: Raspberry Pi 5, MediaPipe full, 2 cores, 1080×1920 video. Inference only (frame in, keypoints out); decoding and rep counting are not included. The end-to-end live load (target 15 fps) also holds: 14.92 / 15.0 fps (Step 2 of the same RESULT.md).
- **Rep-count MAE**: 9 public CC BY videos (5 curls, 4 squats). Mean absolute error between the reps MediaPipe full counted and the answer key, one video counted as one set. The answers were read by an AI (ROY-712), not hand-labelled.

## Quick start

Requires Node 22.22+, Python 3.13, and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/roy4222/groundedcoach.git
cd groundedcoach
```

**Frontend** (mock mode: the dev server's Worker answers `/api/*` with fake data; no backend and no keys needed)

```bash
npm --prefix src/web ci
npm --prefix src/web run dev      # opens http://localhost:5173; other port: npm --prefix src/web run dev -- --port 5174
```

**Backend** (fixture mode: returns the sample report from the contract; no model and no keys needed)

```bash
uv sync --frozen
GC_API_OPEN=1 GC_API_RUNNER=fixture uv run python -m groundedcoach.api   # binds 127.0.0.1 only, default port 8080; other port: add GC_API_PORT=8081
curl -i http://127.0.0.1:8080/api/health                                # in another terminal; returns 200
```

- `GC_API_OPEN=1` turns off the demo code and the rate limit. Use it for local development only.
- The camera and sample-video modes need the browser-side MediaPipe files (not in git): run `scripts/fetch_pose_models.sh lite full` to download the models, then `node src/web/scripts/pose-assets.ts` to put them in `src/web/public/pose/`.
- To run the whole pipeline (the orchestrator) you need an OpenRouter key and the model files: set `OPENROUTER_API_KEY`, `GC_MODEL_DIR`, and so on as in [`.env.example`](.env.example) (see [`src/groundedcoach/config.py`](src/groundedcoach/config.py)), and drop `GC_API_RUNNER=fixture`. Never commit `.env` or API keys.

## Deployment

**Frontend**: deployed to Cloudflare Workers (static assets plus the Worker used for mock mode). The maintainer runs this on a machine that is signed in to Cloudflare:

```bash
cd src/web
node scripts/pose-assets.ts --sample   # wasm + lite + full models + the Kimmerle sample video (read from GC_VIDEO_DIR, not in the repo)
npm run build
npx wrangler deploy
```

- A static asset on Cloudflare Workers is limited to **25 MiB per file** ([Workers limits](https://developers.cloudflare.com/workers/platform/limits/#static-assets)). The wasm (14.1 MiB), full (9.0 MiB), and lite (5.5 MiB) fit; heavy (29.2 MiB) doesn't, so **the deployed build ships only lite + full**.
- The gear menu on the live page lists only the models that are actually in `src/web/public/pose/models/` at build time, so the deployed build never shows heavy.
- `npm run deploy` does all three steps (`predeploy` runs `pose-assets.ts --sample` and aborts if a file is missing).

**Backend**: installing and running it on the Pi is in [`deploy/pi/INSTALL.md`](deploy/pi/INSTALL.md) and [`deploy/pi/RUNBOOK.md`](deploy/pi/RUNBOOK.md). The public entry point (Cloudflare Tunnel, only `/api/` is let through) is in [`deploy/tunnel/README.md`](deploy/tunnel/README.md).

## Development

```bash
uv sync                      # Python 3.13 (.python-version); dependencies in pyproject.toml
scripts/verify               # ruff + pytest; --quick skips tests that need real videos
scripts/scan_public.sh       # before going public: scan for internal addresses, accounts, keys, video files; --history also scans git history
uv run python scripts/gen_env_example.py   # regenerate .env.example from env.d/*.env; --check only compares
gh pr checks <PR number>     # see CI (.github/workflows/backend.yml runs scripts/verify)
npm --prefix src/web test    # frontend vitest; typecheck, lint, and e2e are in src/web/README.md
```

- New checks go in `scripts/verify.d/`, environment variables in `env.d/`, experiment results in `experiments/`: see [`docs/dev/README.md`](docs/dev/README.md). Frontend: [`src/web/README.md`](src/web/README.md).
- Data and model paths are set with environment variables (or `.env`), never hard-coded: `GC_DATA_DIR`, `GC_VIDEO_DIR`, `GC_MODEL_DIR`, `GC_RUNS_DIR`, `OPENROUTER_API_KEY`, … The full list is in `src/groundedcoach/config.py`.
- Exercise standards (ACE / NASM / NSCA): [`docs/standards/form_standards.md`](docs/standards/form_standards.md). Test-video licenses: [`docs/standards/SOURCES.md`](docs/standards/SOURCES.md). Per-exercise rule files: `src/groundedcoach/exercises/<exercise>/rules.json`.

### How the Verifier works (ROY-673)

- Station 60, `agents/stations/60_verify.py`: every sentence of the Coach's draft is checked against the rules (`verifier/checks/`). If one fails and the mistake is in the text itself (a rep count, a body part that can't be seen, praise), a language model rewrites it once (the prompt comes through MCP as `verifier_rewrite`). If a field that code fills in is wrong (rule ID, evidence), rewriting the text can't fix it, so it goes straight to the fixed sentence. If the rewrite still fails, or it brings in a number that isn't in the facts, it is replaced by a fixed sentence (`verifier/templates.py`).
- Passing the rules is not enough: every check a sentence cites (`check_ids`) must also be allowed to be said (`can_say`) in the verdict table. If any one can't be said, the sentence doesn't pass and goes straight to the fixed sentence. This is the same rule as the Report contract (ROY-759).
- Fixed and rewritten sentences follow the report's `lang`. A Chinese report names exercises with `TOPIC_NAMES_ZH` in its fixed sentences, and rejects a rewrite or a Coach sentence that contains English words.
- A sentence whose rewrite failed is moved whole into the report's `removed` (the original is left unchanged), and its fixed sentence goes into `cannot_judge`. The same holds for the summary: the contract's required summary section points to a new fixed sentence with id `<original id>_undecidable`. `summary` and `next_set_tip` follow the contract and switch to the checked summary and next-set sentences. Every sentence that is not verified gets one row in `runs/verification_log.csv` (19 columns, mode = system2).
- Grounding rate: `uv run python -m groundedcoach.verifier.grounding <report file>`. The denominator counts only form and tempo sentences in `to_fix` and `did_well` (rep-count sentences, praise, the summary, and next-set advice don't count; neither do `removed` or `cannot_judge`). The numerator is those that carry a `rule_id` or a model probability (`basis.model`) and a non-empty `evidence`. Anything below 100% exits with code 1; at release time, below 100% means the job failed.

## Team

| Member | Student ID | Responsibilities | Contribution |
| --- | --- | --- | --- |
| 盧柏宇 (Po-Yu Lu) | 412401355 | System architecture, MCP Server/Client integration, Multi-Agent orchestration, web UI & live demo | 60% |
| 李政廣 (Cheng-Kuang Li) | 412401329 | Pose estimation experiments, exercise form standards & poster presentation | 20% |
| 劉惟恩 (Wei-En Liu) | 412401496 | Verification testing, exercise standards documentation & poster presentation | 20% |

Advisor: Guan-Yun Wang.

## License and credits

MIT, see [LICENSE](LICENSE). Test videos keep their own licenses, see [`docs/standards/SOURCES.md`](docs/standards/SOURCES.md). The sample video in the demo and in the screenshots is "Bicep Curl Dumbbell" by David Kimmerle (CC BY). Coach G is the project's own mascot.
