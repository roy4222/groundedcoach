# GroundedCoach

An AI exercise coach whose advice is grounded: the browser tracks your skeleton and counts reps, then an MCP multi-agent pipeline writes feedback for the set, and every sentence is checked against cited rules before you see it.

Final project for *AI Language Model System Integration* (115-1), Dept. of Information Management, Fu Jen Catholic University. Group 03.

**Demo video (1 min):** <https://youtu.be/_QfYY-fNc3k> · **Static demo site:** <https://groundedcoach-demo.roy422roy.workers.dev> · **License:** MIT ([LICENSE](LICENSE))

[![GroundedCoach · System Demo (English)](docs/readme/demo-thumbnail.jpg)](https://youtu.be/_QfYY-fNc3k)

> The static demo site is a recording. It plays the demo video and shows the system screens; it does not call the backend, so it stays up after the Raspberry Pi and Mac mini are turned off.

## Problem

- Beginners can't tell what is wrong with their form, and bad form leads to injury.
- Generic AI coaches make things up: they invent standards or describe body parts the camera can't see.
- Personal trainers are expensive.

## What GroundedCoach does

- **Live mode** (`/live`): a phone or laptop camera films the set. MediaPipe runs in the browser to draw the skeleton, measure joint angles, count reps, and score each rep. When the set ends it goes to the AI coach automatically.
- **Upload mode** (`/upload`): pick an exercise and a video of one set; progress shows on the same page and the report opens when it's ready.
- **Every sentence has a basis**: rules come from ACE, NASM, and NSCA ([`docs/standards/`](docs/standards/)). The Coach may only use measurements and rules it fetched; the Verifier checks each sentence, rewrites it once if it fails, and otherwise replaces it with a fixed "can't tell" sentence.
- **Five exercises with 3D demos**: dumbbell biceps curl, shoulder press, lateral raise, goblet squat, and row.
- Mobile-first; English and Chinese UI.

## Architecture

Set video → **Vision** (skeleton, reps, keyframes) → **Judge** (per-rep verdict from a decision model) → **Coach** (writes advice from those facts only) → **Verifier** (checks each sentence against the rules; keep, rewrite once, or "can't tell").

Seven MCP sub-servers are mounted by namespace on one FastMCP server (names follow [`contracts/mcp/*.json`](contracts/mcp/)). Every tool is marked read-only or write, and the Coach and Verifier may only call read-only tools. Every tool, resource, and prompt call is written to `runs/mcp_audit.jsonl`.

| Namespace | Role |
| --- | --- |
| `vision` | Skeleton, rep counting, rep segmentation, keyframes |
| `standards` | Exercise rules, questions, and sources (read-only resources) |
| `judge` | One rep's keyframes → decision-model probabilities |
| `verifier` | Checks each coaching claim; `verifier_rewrite` prompt |
| `profile` | User background and the policy derived from it |
| `session` | Results, reports, history, weekly stats, rest advice |
| `coach` | Prompts for the report and next-set tip; numbers are filled in by code |

(The Chinese README, [README.zh.md](README.zh.md), keeps the full Mermaid diagram and the tool-by-tool table.)

## KPIs

| Metric | Value | Source |
| --- | --- | --- |
| Grounded-advice rate | TBD | not measured in the repo yet |
| Pi 5 pose speed | 21.1 fps | [`experiments/X4c_pi_pose/RESULT.md`](experiments/X4c_pi_pose/RESULT.md) |
| Rep-count MAE | 1.00 reps/set | [`experiments/D2b2_pose_backend_compare/RESULT.md`](experiments/D2b2_pose_backend_compare/RESULT.md) |

## Quick start

Requires Node 22.22+, Python 3.13, and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/roy4222/groundedcoach.git
cd groundedcoach
npm --prefix src/web ci && npm --prefix src/web run dev          # frontend, mock mode: http://localhost:5173
uv sync --frozen
GC_API_OPEN=1 GC_API_RUNNER=fixture uv run python -m groundedcoach.api   # backend, fixture mode, 127.0.0.1:8080
```

To run the full pipeline, copy [`.env.example`](.env.example), set `OPENROUTER_API_KEY` and `GC_MODEL_DIR`, and drop `GC_API_RUNNER=fixture`. Never commit `.env` or API keys.

## Team

| Member | Responsibilities | Contribution |
| --- | --- | --- |
| 李政廣 | TBD | TBD % |
| 盧柏宇 | TBD | TBD % |
| 劉惟恩 | TBD | TBD % |

## License and credits

MIT, see [LICENSE](LICENSE). Test videos keep their own licenses, see [`docs/standards/SOURCES.md`](docs/standards/SOURCES.md). Sample video in the demo and screenshots: "Bicep Curl Dumbbell" by David Kimmerle (CC BY).
