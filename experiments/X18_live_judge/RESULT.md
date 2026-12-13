# X18_live_judge: ask the decision model on every rep, directly and over MCP

> How to rerun: [README.md](README.md) (Traditional Chinese). Design for wiring it into the live paths: [DESIGN.md](DESIGN.md).
> Source of every number below: `raw/20261213T222550/` (generated table: `raw/20261213T222550/summary.md`).

## Question

Boss decided on 2026-12-13 that during a recording both the rules and the decision model must judge every rep as soon as it ends, and the model must be called over MCP. Today the model is asked only after a set ends (station 40_judge). Before building it we need to know:

1. Latency and cost of one model call per rep, for 1 and 3 keyframes, for every candidate model, and how much latency the MCP path adds on top of calling `OpenRouterJudge` directly.
2. How often the model's answer (C8 `cross_check`, which uses `model_verdict`) agrees with the backend rules on the same reps, rule by rule.
3. Whether OpenRouter Decisions has a GPT-family decision model (if yes, measure it too).
4. How to wire it into the live page and `/stream` (design, see DESIGN.md).
5. Which model to use live, how many frames per rep, and whether to keep a fallback.

Working threshold (not a hard pass/fail): the result for a rep should arrive before the next rep ends. In this clip a rep lasts 2.38–2.67 s.

## Setup

| Item | Value |
|---|---|
| machine | Mac mini (Apple M4), `hw.model` Mac16,10 |
| network | home LAN, wired Ethernet (`en0`) |
| versions | macOS 26.2, Python 3.13.12, httpx 0.28.1, fastmcp 4.0.3, mediapipe 1.3.0 (pose `mediapipe_full`) |
| models (as returned) | `google/gemini-decision-1-20261111`, `typesafe/jev-1.14-20261014`, `cloudflare/clef-flash` (pinned to Cloudflare, production default), `openai/gpt-6-luna-decisions-20261006` |
| date | 2026-12-13 22:25–22:27 +08:00 (pilot 22:24) |
| commit | `e9a51d18+dirty` (dirty = this folder, not yet committed; `run.py` is the committed version) |

Command (repo root; the key file and the model folder are given by path, never printed):

```bash
GC_ENV_FILE=<env file> GC_MODEL_DIR=<model dir> \
  uv run python experiments/X18_live_judge/run.py \
  --video "$T/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4" \
  --work-dir "$T/full"
# exit=1 (10 of 160 calls failed, all GPT HTTP 400; see Numbers)
```

Inputs and method:

- Video: David Kimmerle, "Bicep Curl Dumbbell", <https://www.youtube.com/watch?v=P8MNX2ocp2U>, CC BY 3.0 (the live page's sample clip), sha256 `a1e1e0db…`. `run.py` analyzes it with the production CLI (`gc analyze --exercise bicep_curl`): 10 reps counted, view `34`, keyframes 768×432 JPEG, 16–19 KB each.
- Keyframes per rep as the backend picks them today (D2a3): 1 frame = `bottom`; 3 frames = `bottom, mid, top` in session order (the order 40_judge sends).
- Questions: the bicep curl bank minus the front-only question: `arm_visible` (visibility), `whole_body_in_frame`, `upper_arm_swing` (→ rule `upper_arm_swing`), `torso_swing` (→ rule `trunk_swing`), `top_range`.
- Direct path: `OpenRouterJudge.ask(frames, context, questions, model=…)`. MCP path: `judge_ask_rep` on the main server from `build_main()`, through an in-memory `fastmcp.Client(main)`, the same way the pipeline connects (`agents/runner.open_mcp`). Same frames, context text and questions on both paths.
- Settings on both paths: cache `refresh` (always calls the API, keeps the raw response), no fallback, 0 retries, `GC_JUDGE_TIMEOUT_S=10`. GPT is not in production's model table; `run.py` adds the alias `gpt` in its own process only (no change to `src/`).
- Order: rep by rep, frame count, model; the two paths of a pair alternate which goes first; one request at a time. One warm-up call per model first (not in the tables, cost included in the total).
- Latency = wall clock around the call. For MCP calls the tool result also carries the service's own timing of the model call (`latency_ms`), so `wall − latency_ms` is the overhead outside the model call (MCP + service bookkeeping).

## Numbers

### Q1. Latency and cost per call

10 reps per row. Latency over successful calls only. Tokens and cost from each response's `usage`.

| Path | Model | Frames | OK | p50 (s) | p90 (s) | min–max (s) | Input tokens (median) | Cost per call, median (USD) | Subtotal (USD) |
|---|---|---|---|---|---|---|---|---|---|
| direct | jev | 1 | 10/10 | 0.24 | 0.32 | 0.22–0.36 | 1881 | 0.00007902 | 0.00079031 |
| direct | jev | 3 | 10/10 | 0.28 | 0.30 | 0.26–0.30 | 3755 | 0.00015773 | 0.00157689 |
| direct | clef | 1 | 10/10 | 0.39 | 0.57 | 0.26–0.57 | 1219 | 0.00004632 | 0.00046326 |
| direct | clef | 3 | 10/10 | 0.49 | 0.67 | 0.34–0.99 | 1901 | 0.00007224 | 0.00072242 |
| direct | gemini | 1 | 10/10 | 0.95 | 1.62 | 0.35–1.92 | 1816 | 0.00018160 | 0.00181610 |
| direct | gemini | 3 | 10/10 | 1.07 | 1.60 | 0.65–1.61 | 4024 | 0.00040240 | 0.00402410 |
| direct | gpt | 1 | 6/10 | 0.39 | 0.54 | 0.33–0.58 | 1348 | 0.00013480 | 0.00080880 |
| direct | gpt | 3 | 8/10 | 0.46 | 0.52 | 0.36–0.53 | 2026 | 0.00020260 | 0.00162080 |
| mcp | jev | 1 | 10/10 | 0.25 | 0.28 | 0.23–0.29 | 1882 | 0.00007904 | 0.00079052 |
| mcp | jev | 3 | 10/10 | 0.28 | 0.31 | 0.27–0.33 | 3753 | 0.00015765 | 0.00157672 |
| mcp | clef | 1 | 10/10 | 0.41 | 0.56 | 0.20–0.60 | 1219 | 0.00004632 | 0.00046326 |
| mcp | clef | 3 | 10/10 | 0.42 | 0.69 | 0.34–0.71 | 1901 | 0.00007224 | 0.00072242 |
| mcp | gemini | 1 | 10/10 | 0.70 | 1.36 | 0.27–1.62 | 1816 | 0.00018160 | 0.00181610 |
| mcp | gemini | 3 | 10/10 | 0.94 | 1.56 | 0.41–1.74 | 4024 | 0.00040240 | 0.00402410 |
| mcp | gpt | 1 | 7/10 | 0.39 | 0.56 | 0.36–0.76 | 1348 | 0.00013480 | 0.00094360 |
| mcp | gpt | 3 | 9/10 | 0.42 | 0.57 | 0.40–0.65 | 2026 | 0.00020260 | 0.00182340 |

Failures: all 10 are GPT, HTTP 400, same message every time: "This request requires moderation, and image moderation is not available on this endpoint." (`responses/*_gpt_*`, e.g. `0007_mcp_gpt_1f_rep1.json`). The same images succeeded on other calls, so it is intermittent (10 of 40 GPT calls, 25%). No other model failed (120/120).

Gemini was slower than in X1a (X1a median 0.57–0.69 s with 1 frame and 4 short questions; here p50 0.70–1.07 s, p90 up to 1.62 s). The demo figure of 1.7 s p50 (3 frames, Gemini) was measured with all reps of a set asked at once (`GC_ORCH_MODE=parallel`); this run asks one at a time.

### Q1. How much MCP adds

| Model | Frames | Pairs | MCP − direct, p50 (ms) | MCP − direct, p90 (ms) | MCP wall − model call, p50 (ms) | same, p90 (ms) |
|---|---|---|---|---|---|---|
| jev | 1 | 10 | 13.0 | 51.2 | 6.4 | 9.0 |
| jev | 3 | 10 | 6.2 | 30.2 | 7.5 | 8.2 |
| clef | 1 | 10 | 15.5 | 220.4 | 7.3 | 9.9 |
| clef | 3 | 10 | −13.7 | 199.9 | 7.6 | 8.7 |
| gemini | 1 | 10 | −211.2 | 68.9 | 7.5 | 9.4 |
| gemini | 3 | 10 | −233.5 | 457.5 | 8.4 | 10.8 |
| gpt | 1 | 4 | 21.1 | 285.7 | 6.4 | 7.6 |
| gpt | 3 | 7 | 3.3 | 117.2 | 5.8 | 9.3 |

- "MCP − direct" pairs two real API calls on the same input; network jitter (up to hundreds of ms) swamps the MCP part, so the sign changes between rows.
- "MCP wall − model call" is measured inside the same call: **5.8–8.4 ms p50, at most 10.8 ms p90.** This is MCP plus the service's own work (read the session JSON, load the question bank, pick the provider, write `judge_calls.jsonl`, write the audit row).
- With the fake model (no network, 30 calls each, `timing.json`): `service.ask_rep` directly p50 0.61 ms / p90 0.65 ms; `judge_ask_rep` over MCP p50 1.74 ms / p90 1.86 ms. **The MCP layer itself adds about 1.1 ms.**
- Connection setup (public endpoint, no key, 5 each): new connection per request p50 26.3 ms, reused connection p50 13.8 ms. `OpenRouterJudge` opens a new connection per call, so keep-alive would save roughly 12 ms per call.

### Q2. Agreement with the backend rules

Backend rules on these 10 reps (`meta.json`): `upper_arm_swing` not flagged on all 10; `trunk_swing` flagged on reps 4 and 9 (via its "or" condition `shoulder_shift_norm` 0.102 and 0.109 > 0.1, while `trunk_swing_deg` is 3.0° and 3.4°, below 10°); `elbow_flare` unobservable from this view; `eccentric_fast` flagged on all 10 but has no model question.
So per model there are 20 comparable rep × rule pairs (2 rules × 10 reps). Statuses are C8's: agree, disagree, model uncertain (`rule_only`), model cannot see (`not_visible`, the visibility question was below 0.5), no model result (the call failed).

| Path | Model | Frames | Agree | Disagree | Model uncertain | Model cannot see | No model result | Agree / comparable | Agree / decided |
|---|---|---|---|---|---|---|---|---|---|
| direct | jev | 1 | 10 | 2 | 8 | 0 | 0 | 50% | 83% |
| direct | jev | 3 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| direct | clef | 1 | 7 | 1 | 0 | 12 | 0 | 35% | 88% |
| direct | clef | 3 | 17 | 2 | 1 | 0 | 0 | 85% | 89% |
| direct | gemini | 1 | 15 | 2 | 3 | 0 | 0 | 75% | 88% |
| direct | gemini | 3 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| direct | gpt | 1 | 0 | 0 | 0 | 12 | 8 | 0% | TBD (none decided) |
| direct | gpt | 3 | 1 | 1 | 0 | 14 | 4 | 5% | 50% |
| mcp | jev | 1 | 13 | 2 | 5 | 0 | 0 | 65% | 87% |
| mcp | jev | 3 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| mcp | clef | 1 | 7 | 1 | 0 | 12 | 0 | 35% | 88% |
| mcp | clef | 3 | 17 | 2 | 1 | 0 | 0 | 85% | 89% |
| mcp | gemini | 1 | 15 | 2 | 3 | 0 | 0 | 75% | 88% |
| mcp | gemini | 3 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| mcp | gpt | 1 | 0 | 0 | 0 | 14 | 6 | 0% | TBD (none decided) |
| mcp | gpt | 3 | 1 | 1 | 0 | 16 | 2 | 5% | 50% |

Which reps and rules did not agree (full list per row in `agreement.json`, key `not_agree`):

- **Disagree, every model with 3 frames: rep 4 and rep 9, `trunk_swing`.** The rule is flagged; the model says "none" with P(yes) 0.00–0.07. Clef with 1 frame disagrees only on rep 9 (rep 4 it could not see). Both reps are flagged only by the `shoulder_shift_norm` "or" condition, just over its 0.1 threshold, with the trunk angle at about 3°.
- Model uncertain: `upper_arm_swing` only. Jev 1 frame: 5–8 reps with P(yes) 0.05–0.14, but "no" needs none + slight ≥ 0.7 and about 0.2 goes to `cannot_tell` (e.g. direct, rep 2: none 0.55 + slight 0.14 = 0.69, cannot_tell 0.18). Gemini 1 frame: reps 4, 8, 10 (P(yes) 0.30–0.44). Clef 3 frames: rep 9 (P(yes) 0.22).
- Model cannot see: Clef 1 frame on reps 2–6 and 8 (`arm_visible` P(true) median 0.49, 12 of 20 calls below 0.5). GPT on almost every rep (`arm_visible` P(true) median 0.01–0.02 on 30 answered calls).
- With 3 frames, Jev and Gemini gave the same decision on every pair on both paths; Jev with 1 frame changed between the two paths on 5 pairs (uncertain on one, no on the other), so 1-frame answers sit near the threshold.

### Q3. GPT-family decision model

Found: `openai/gpt-6-luna-decisions` ("OpenAI: GPT-6 Luna Decisions"). Checked on 2026-12-13:

- Public models API without a key: `GET https://openrouter.ai/api/v1/models?output_modalities=decisions&input_modalities=image` returned 36 image-capable decision models; GPT-6 Luna Decisions is the only OpenAI one. Price $0.10 per million input tokens (same as Gemini Decision 1), one provider (OpenAI), `is_moderated: true`.
- Decisions guide (<https://openrouter.ai/docs/guides/community/multimodal-decisions.md>): lists `openai/gpt-6-luna-decisions`, up to 128 images per request.
- The plain `GET /api/v1/models` (no filter) does not list Decisions models except `typesafe/jev-router`; the filter above is needed.

Measured in Q1 and Q2: 30 of 40 calls answered; the 10 failures are the moderation 400 above; when it answers, it says the arm is not visible on almost every rep, so it gives no usable form verdict here.

### Verifier per rep (Q4 input)

30 runs each (10 reps × 3 rounds), `timing.json`:

- In process, the D6b5 checklist for one rep (`build_rep_checks` on a one-rep session, which runs C8 `cross_check` for all 4 rules): p50 0.22 ms, p90 0.44 ms, max 2.60 ms.
- Over MCP, `verifier_check_claim` with one claim about that rep: p50 2.37 ms, p90 3.95 ms, max 16.25 ms. (This tool has no model input today; a per-rep tool would be similar in cost.)

### Audit

`mcp_audit.jsonl` has one row per MCP call with the `job_id` passed in the call's meta: 80 `judge_ask_rep` rows for the 80 real MCP calls, 31 for the fake-model runs, 30 `verifier_check_claim`. All rows say `ok: true`, including the 4 MCP calls where GPT returned 400: the tool degrades to "not judgeable" instead of raising, so model failures show in `judge_calls.jsonl` (`outcome: provider_error`, 4 rows), not in the audit.

### Cost

| Run | USD |
|---|---|
| pilot (1 rep, all 4 models, both paths, 16 calls; raw kept outside the repo) | 0.00235066 |
| full run (160 calls + 4 warm-up calls) | 0.02442478 |
| **total** | **0.02677544** |

Estimate before the full run: at most 0.0448 USD; cap 0.08 USD. Budget for the experiment: 0.10 USD.

Raw files in `raw/20261213T222550/`: `summary.md`, `calls.jsonl` (160 rows), `responses/` (160 raw records: request with image hashes, response body as received), `warmup.jsonl`, `agreement.json`, `timing.json`, `mcp_audit.jsonl`, `judge_calls.jsonl`, `meta.json`.

## Conclusion

- Calling the model on every rep fits easily: Jev answers in 0.28 s p50 / 0.31 s p90 with 3 frames, Clef in 0.42–0.49 s / 0.67–0.69 s, both far inside a 2.4–2.7 s rep. Gemini is 0.94–1.07 s p50 and up to 1.6 s p90: still inside a rep here, but with little margin.
- Going through MCP costs about 1 ms for the MCP layer and 6–8 ms p50 (≤ 11 ms p90) including the service's bookkeeping. That is under 3% of even the fastest model call. Requiring MCP is not a latency problem.
- With 3 frames, Jev, Gemini and Clef agree with the rules on 90%, 90% and 85% of the 20 comparable pairs. Every disagreement is the same two reps (4, 9) on `trunk_swing`, where the rule fires on a borderline shoulder-shift "or" condition while the trunk angle is about 3°. With 1 frame, agreement drops to 35–75% because the models become unsure or say the arm is not visible.
- GPT-6 Luna Decisions exists, but 25% of its image calls fail with a moderation 400 and it reports the arm as not visible on almost every rep. Do not use it.

Recommendation for live:

| Choice | Recommendation | Numbers behind it |
|---|---|---|
| Model | **Jev 1.14** | fastest and steadiest (3 frames p50 0.28 s, p90 0.31 s, max 0.33 s), 20/20 OK, 90% agreement (same as Gemini), $0.000158 per rep (39% of Gemini's $0.000402) |
| Frames per rep | **3** (`bottom, mid, top`) | 1 frame leaves 5–8 of 20 Jev pairs uncertain (50–65%) versus 0 with 3 frames (90%); costs +0.04 s and +$0.00008 per rep |
| Fallback | **Yes: Clef-flash pinned to Cloudflare**, on timeout / 429 / 5xx only, no retry first | 20/20 OK, 3-frame p90 0.69 s, 85% agreement, cheapest ($0.000072 per rep). Not Gemini (p90 1.6 s) and not GPT |
| Timeout | about 1.5 s for Jev before switching | Jev max 0.36 s across 40 calls |

Limits: one clip, one view (34), one machine and network, 10 reps per cell, one request at a time. The clip has almost no real form faults (no rule fires on `upper_arm_swing`; `trunk_swing` fires only on two borderline reps), so agreement here mostly measures "both say no problem"; it says nothing about catching real faults. Accuracy against labels is X1b's job. Latency from a phone through the tunnel to the backend is not included.

Next:

1. Build the per-rep path from DESIGN.md (new MCP tools that work before the session JSON exists, `/stream` engine hook, live page endpoint).
2. Ask PM whether `trunk_swing`'s `shoulder_shift_norm > 0.1` "or" condition is meant to fire at a 3° trunk angle (reps 4 and 9); all three models disagree with it.
3. X1b: repeat agreement on clips with real faults, and on the front view.
4. Separate finding: the judge context says "3 keyframes (bottom, mid, top) … in time order", but for curls `mid` comes before `bottom` in time (rep 1: mid 2.63 s, bottom 2.96 s, top 3.38 s). Either sort the frames by time or change the text.
