# X1a_decision_probe: three decision models answer the same frame over OpenRouter

> How to rerun: [README.md](README.md) (Traditional Chinese). Each `run.py` run appends one row per model to the Numbers table; old rows are never edited.

## Question

Can we call all three candidate decision models (`typesafe/jev-1.14`, `cloudflare/clef-flash`, `google/gemini-decision-1`) through the OpenRouter Decisions API with one image and the same 4 questions, and what latency, input tokens, cost and serving provider does each call get?
Pass: every call returns HTTP 200 with answers to all 4 questions. This feeds the X1 model choice (latency, format, cost). Accuracy is out of scope (X1b).

## Setup

| Item | 2026-12-10 run | 2026-12-11 runs (two) |
|---|---|---|
| machine | Mac mini (exact model not recorded) | Mac mini (Apple M4), `hw.model` Mac16,10 |
| network | TBD (not recorded) | home LAN, wired Ethernet |
| versions | Python `urllib` (versions not recorded), one new connection per call | macOS 26.2, Python 3.13.12, httpx 0.28.1, one new connection per call (includes the TLS handshake), 60 s timeout |
| models (as returned) | `typesafe/jev-1.14-20261014`, `cloudflare/clef-flash`, `google/gemini-decision-1-20261111` | same |
| date | 2026-12-10 22:41 +08:00 | 2026-12-11 08:58 and 09:08 +08:00 |
| commit | none (ad-hoc script in a temp directory) | `729818f` (08:58), `3362180` (09:08, after the self-review fixes) |

Command used for both 2026-12-11 runs, from the repo root:

```bash
uv run python experiments/X1a_decision_probe/run.py \
  --image experiments/X1a_decision_probe/frames/bicep_curl_34side_dumbbell_kimmerle_P8MNX2ocp2U_t6s_512x288.jpg \
  --runs 5
```

Inputs:

- Image: `frames/bicep_curl_34side_dumbbell_kimmerle_P8MNX2ocp2U_t6s_512x288.jpg`, 512×288 JPEG, sha256 starts with `2452e11b`. A frame at about 6.0 s of David Kimmerle, "Bicep Curl Dumbbell", <https://www.youtube.com/watch?v=P8MNX2ocp2U>, YouTube CC BY 3.0. Both runs used this exact file.
- Questions: 4 fixed questions in `run.py` (`arm_visible` noul, `upper_arm_swing` choice, `torso_lean_back` noul, `form_score` score), identical in both runs.
- Request: the image goes in the top-level `state` array as an `image_url` data URL. Calls run in rounds: Jev, then Clef-flash, then Gemini, five rounds.

## Numbers

Columns:

- **Run**: start time (local, +08:00) · machine · commit (`+dirty` means the repo had uncommitted changes when the run started).
- **OK**: calls with HTTP 200 and all 4 answers / all calls.
- **Latency per call (s)**: from sending the request to receiving the full response.
- **Input tokens, Cost per call (USD)**: `usage.input_tokens` and `usage.cost` from each response. Shown once when every call has the same value.
- **Subtotal (USD)**: cost of this model in this run.
- **Provider**: the response's `provider` field, × count.

| Run | Model | OK | Latency per call (s) | Median (s) | Input tokens | Cost per call (USD) | Subtotal (USD) | Provider | Raw responses |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-10 22:41 · Mac mini · none (temp script) | typesafe/jev-1.14 | 5/5 | 0.39–0.40 (per-call values not saved) | 0.39 | 925, 922, 927, 925, 926 | 0.00003885, 0.00003872, 0.00003893, 0.00003885, 0.00003889 | 0.00019425 | TypeSafe×5 | `raw/20261210_tmp-probe/` |
| 2026-12-10 22:41 · Mac mini · none (temp script) | cloudflare/clef-flash | 5/5 | 0.40–1.07 (per-call values not saved) | 0.59 | 628 | 0.00002148, 0.00002386, 0.00002386, 0.00002386, 0.00002148 | 0.00011455 | DeepInfra×2, PrimeIntellect×2, Cloudflare×1 | `raw/20261210_tmp-probe/` |
| 2026-12-10 22:41 · Mac mini · none (temp script) | google/gemini-decision-1 | 5/5 | 0.55–1.78 (per-call values not saved) | 0.64 | 1415 | 0.00014150 | 0.00070750 | Google AI Studio×5 | `raw/20261210_tmp-probe/` |
| 2026-12-11 08:58 · Mac16,10 macOS 26.2 arm64 · 729818f | typesafe/jev-1.14 | 5/5 | 1.01, 0.80, 0.44, 0.41, 0.39 | 0.44 | 924, 926, 926, 925, 926 | 0.00003881, 0.00003889, 0.00003889, 0.00003885, 0.00003889 | 0.00019433 | TypeSafe×5 | `raw/20261211T085821/` |
| 2026-12-11 08:58 · Mac16,10 macOS 26.2 arm64 · 729818f | cloudflare/clef-flash | 5/5 | 1.33, 1.28, 0.79, 1.22, 0.97 | 1.22 | 628 | 0.00002148, 0.00002148, 0.00002386, 0.00002148, 0.00002386 | 0.00011216 | DeepInfra×3, Cloudflare×1, PrimeIntellect×1 | `raw/20261211T085821/` |
| 2026-12-11 08:58 · Mac16,10 macOS 26.2 arm64 · 729818f | google/gemini-decision-1 | 5/5 | 0.69, 1.01, 0.63, 0.89, 0.56 | 0.69 | 1415 | 0.00014150 | 0.00070750 | Google AI Studio×5 | `raw/20261211T085821/` |
| 2026-12-11 09:08 · Mac16,10 macOS 26.2 arm64 · 3362180 | typesafe/jev-1.14 | 5/5 | 0.46, 0.45, 0.40, 0.76, 0.80 | 0.46 | 925, 924, 923, 926, 926 | 0.00003885, 0.00003881, 0.00003877, 0.00003889, 0.00003889 | 0.00019421 | TypeSafe×5 | `raw/20261211T090829/` |
| 2026-12-11 09:08 · Mac16,10 macOS 26.2 arm64 · 3362180 | cloudflare/clef-flash | 5/5 | 1.32, 1.14, 0.92, 1.26, 1.18 | 1.18 | 628 | 0.00002386, 0.00002386, 0.00002386, 0.00002148, 0.00002386 | 0.00011693 | PrimeIntellect×3, Cloudflare×1, DeepInfra×1 | `raw/20261211T090829/` |
| 2026-12-11 09:08 · Mac16,10 macOS 26.2 arm64 · 3362180 | google/gemini-decision-1 | 5/5 | 0.57, 0.56, 0.56, 1.80, 0.65 | 0.57 | 1415 | 0.00014150 | 0.00070750 | Google AI Studio×5 | `raw/20261211T090829/` |
<!-- X1a: run.py inserts new rows above this line; do not delete it -->

Raw files:

- `raw/<run start>/<model>_<round>.json`: each response body exactly as received.
- `raw/<run start>/meta.json`: machine, commit, image sha256, questions, per-call numbers and total cost of that run.
- `raw/20261210_tmp-probe/`: the 2026-12-10 responses, copied unchanged from the temp directory. Its latencies are only the range and median recorded in Linear ROY-599; per-call values were not saved. Its three `*_deny.json` files are one extra call per model with `provider.data_collection=deny`. All three returned answers. They are not in the table.

## Conclusion

In all three runs (one on 2026-12-10, two on 2026-12-11), all three models returned HTTP 200 with all 4 answers on every call: 15/15 each time.
A full run (3 models × 5 calls) cost about 0.001 USD (0.00101399 and 0.00101864 on 2026-12-11). Per call, Gemini costs the most (0.0001415); Jev costs about 0.000039 and Clef-flash about 0.000021–0.000024.
Jev had the lowest median latency in every run (0.39, 0.44, 0.46 s). Clef-flash was the slowest in both 2026-12-11 runs (median 1.22 s and 1.18 s, versus 0.59 s on 2026-12-10). Clef-flash also switched between three providers within each run.

Limits: one frame, one machine, one network, five calls per model per run. Latency moves noticeably between runs, so treat these numbers as a rough order, not a ranking. Accuracy is not measured here (X1b).

Next: X1b compares the three models' accuracy on the same data. D3b pins Clef-flash to one provider so its probabilities are reproducible.
