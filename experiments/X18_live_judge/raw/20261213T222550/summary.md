# X18 run 2026-12-13 22:25 +0800 · Mac16,10 macOS 26.2 arm64 · e9a51d18+dirty

## Latency and cost per call (wall clock around the call)

| Path | Model | Frames | OK | p50 (s) | p90 (s) | min–max (s) | Input tokens (median) | Cost per call, median (USD) | Subtotal (USD) | Provider |
|---|---|---|---|---|---|---|---|---|---|---|
| direct | clef | 1 | 10/10 | 0.39 | 0.57 | 0.26–0.57 | 1219 | 0.00004632 | 0.00046326 | Cloudflare×10 |
| direct | clef | 3 | 10/10 | 0.49 | 0.67 | 0.34–0.99 | 1901 | 0.00007224 | 0.00072242 | Cloudflare×10 |
| direct | gemini | 1 | 10/10 | 0.95 | 1.62 | 0.35–1.92 | 1816 | 0.00018160 | 0.00181610 | Google AI Studio×10 |
| direct | gemini | 3 | 10/10 | 1.07 | 1.60 | 0.65–1.61 | 4024 | 0.00040240 | 0.00402410 | Google AI Studio×10 |
| direct | gpt | 1 | 6/10 | 0.39 | 0.54 | 0.33–0.58 | 1348 | 0.00013480 | 0.00080880 | OpenAI×6, —×4 |
| direct | gpt | 3 | 8/10 | 0.46 | 0.52 | 0.36–0.53 | 2026 | 0.00020260 | 0.00162080 | OpenAI×8, —×2 |
| direct | jev | 1 | 10/10 | 0.24 | 0.32 | 0.22–0.36 | 1881 | 0.00007902 | 0.00079031 | TypeSafe×10 |
| direct | jev | 3 | 10/10 | 0.28 | 0.30 | 0.26–0.30 | 3755 | 0.00015773 | 0.00157689 | TypeSafe×10 |
| mcp | clef | 1 | 10/10 | 0.41 | 0.56 | 0.20–0.60 | 1219 | 0.00004632 | 0.00046326 | Cloudflare×10 |
| mcp | clef | 3 | 10/10 | 0.42 | 0.69 | 0.34–0.71 | 1901 | 0.00007224 | 0.00072242 | Cloudflare×10 |
| mcp | gemini | 1 | 10/10 | 0.70 | 1.36 | 0.27–1.62 | 1816 | 0.00018160 | 0.00181610 | Google AI Studio×10 |
| mcp | gemini | 3 | 10/10 | 0.94 | 1.56 | 0.41–1.74 | 4024 | 0.00040240 | 0.00402410 | Google AI Studio×10 |
| mcp | gpt | 1 | 7/10 | 0.39 | 0.56 | 0.36–0.76 | 1348 | 0.00013480 | 0.00094360 | OpenAI×7, —×3 |
| mcp | gpt | 3 | 9/10 | 0.42 | 0.57 | 0.40–0.65 | 2026 | 0.00020260 | 0.00182340 | OpenAI×9, —×1 |
| mcp | jev | 1 | 10/10 | 0.25 | 0.28 | 0.23–0.29 | 1882 | 0.00007904 | 0.00079052 | TypeSafe×10 |
| mcp | jev | 3 | 10/10 | 0.28 | 0.31 | 0.27–0.33 | 3753 | 0.00015765 | 0.00157672 | TypeSafe×10 |

## MCP overhead with the real models

| Model | Frames | Pairs | MCP − direct, p50 (ms) | MCP − direct, p90 (ms) | MCP wall − inner model call, p50 (ms) | same, p90 (ms) |
|---|---|---|---|---|---|---|
| clef | 1 | 10 | 15.5 | 220.4 | 7.3 | 9.9 |
| clef | 3 | 10 | -13.7 | 199.9 | 7.6 | 8.7 |
| gemini | 1 | 10 | -211.2 | 68.9 | 7.5 | 9.4 |
| gemini | 3 | 10 | -233.5 | 457.5 | 8.4 | 10.8 |
| gpt | 1 | 4 | 21.1 | 285.7 | 6.4 | 7.6 |
| gpt | 3 | 7 | 3.3 | 117.2 | 5.8 | 9.3 |
| jev | 1 | 10 | 13.0 | 51.2 | 6.4 | 9.0 |
| jev | 3 | 10 | 6.2 | 30.2 | 7.5 | 8.2 |

## MCP overhead with the fake model (no network)

- service.ask_rep direct: n=30, p50 0.61 ms, p90 0.65 ms, max 0.76 ms
- judge_ask_rep over MCP: n=30, p50 1.74 ms, p90 1.86 ms, max 2.00 ms

## Verifier per rep

- build_rep_checks for one rep (in process): n=30, p50 0.22 ms, p90 0.44 ms, max 2.60 ms
- verifier_check_claim over MCP: n=30, p50 2.37 ms, p90 3.95 ms, max 16.25 ms

## Connection setup (public endpoint, no key)

- new connection per request: n=5, p50 26.30 ms, p90 30.90 ms, max 33.50 ms
- reused connection: n=5, p50 13.80 ms, p90 15.70 ms, max 16.10 ms

## Agreement with the backend rules (C8 cross_check)

| Path | Model | Frames | Comparable (rep × rule) | Agree | Disagree | Model uncertain | Model cannot see | No model result | Agree / comparable | Agree / decided |
|---|---|---|---|---|---|---|---|---|---|---|
| direct | gemini | 1 | 20 | 15 | 2 | 3 | 0 | 0 | 75% | 88% |
| direct | gemini | 3 | 20 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| direct | jev | 1 | 20 | 10 | 2 | 8 | 0 | 0 | 50% | 83% |
| direct | jev | 3 | 20 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| direct | clef | 1 | 20 | 7 | 1 | 0 | 12 | 0 | 35% | 88% |
| direct | clef | 3 | 20 | 17 | 2 | 1 | 0 | 0 | 85% | 89% |
| direct | gpt | 1 | 20 | 0 | 0 | 0 | 12 | 8 | 0% | TBD |
| direct | gpt | 3 | 20 | 1 | 1 | 0 | 14 | 4 | 5% | 50% |
| mcp | gemini | 1 | 20 | 15 | 2 | 3 | 0 | 0 | 75% | 88% |
| mcp | gemini | 3 | 20 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| mcp | jev | 1 | 20 | 13 | 2 | 5 | 0 | 0 | 65% | 87% |
| mcp | jev | 3 | 20 | 18 | 2 | 0 | 0 | 0 | 90% | 90% |
| mcp | clef | 1 | 20 | 7 | 1 | 0 | 12 | 0 | 35% | 88% |
| mcp | clef | 3 | 20 | 17 | 2 | 1 | 0 | 0 | 85% | 89% |
| mcp | gpt | 1 | 20 | 0 | 0 | 0 | 14 | 6 | 0% | TBD |
| mcp | gpt | 3 | 20 | 1 | 1 | 0 | 16 | 2 | 5% | 50% |

total_cost_usd=0.02442478 calls=160 stopped=None
