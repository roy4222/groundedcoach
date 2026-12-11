# X13_mock_longterm: can mock data carry the weekly analysis page?

> How to rerun: [README.md](README.md) (Traditional Chinese). **Every number below is mock data.** It shows the page can be drawn. It is not evidence that anyone improved.

## Question

Real users will have only a handful of sets by 12/18, so the weekly analysis page (D8c2) and the training history page (D8c1) will be demoed with mock data. We generate 3 demo users × 4 weeks, serve it through the real API, and check three things. Does `GET /api/users/{id}/weekly` return enough to draw a weekly page? How fast does it answer? What is still missing?

## Setup

| Item | Value |
|---|---|
| machine | Linux x86_64 VM (dev machine), Intel Xeon w7-2595X, 12 logical CPUs. Not a Pi 5. Shared machine: load average about 12 during the run |
| network | n/a: client and API on the same machine over 127.0.0.1 |
| versions | Linux 6.17, Python 3.13.15, starlette 1.10.0, uvicorn 0.54.0, httpx 0.28.1, fastmcp 4.0.3 |
| date | 2026-12-11 14:26 +08:00 |
| commit | `d6a1ac5` on branch `roy-667-d5b1-history`: main `e5b1777` (with C1c and D13) plus the unmerged ROY-675 (D5a) and ROY-682 (D1e) branches. To be rerun on the merged commit before the PR |

Command used, copied exactly:

```bash
uv run python experiments/X13_mock_longterm/run.py --seed 7 --weeks 4 --n 50
```

Inputs: no videos and no model calls. `run.py` generates the data with `python -m groundedcoach.store.mockgen --users 3 --weeks 4 --seed 7 --end 2026-12-11` (end = the day of the run) into a temp folder. Rerunning that mockgen command twice gives tree sha256 `ed8bb80d…f9e5076e0e` both times. It then starts `python -m groundedcoach.api` on 127.0.0.1 with `GC_DATA_DIR` = `GC_RUNS_DIR` = that folder and `GC_API_OPEN=1`.

## Data format

One video = one set = one session file. Several sets on the same day = one workout (12/10 decision 8).

| File | Format | Size (this run) |
|---|---|---|
| `sessions/<session_id>.json` | contract `Session`, `source.type = "mock"`, D13 per-rep `metrics`, `set_metrics` and `metrics_meta` | 130 files, median 23.4 KB, max 27.4 KB |
| `users/<id>/reports/<session_id>.json` | contract `Report`, `meta.source = "mock"`, summary starts with "Demo data (mock)" / 「示範資料（mock）」 | 130 files, median 27.3 KB, max 32.8 KB |
| `users/<id>/profile.json` | contract `UserProfile`, identical to `contracts/fixtures/user_profile/<id>.json` | 3 files |
| `users/<id>/index.json`, `session_owners/` | D5a store index (one row per saved report) | — |

All 130 sessions and 130 reports pass `scripts/contract_check.py --schema session|report` and the Zod `npm run validate` (cross-field rules, including "every metric key is in `metrics_meta`").

How the mock data is generated (numbers are made up): training days per week follow the profile's `weekly_frequency` (±1, at least 1). Each rep is flagged per rule with a probability that depends on the level and shrinks each week: beginner ×0.7 per week, intermediate ×0.85, advanced ×0.95. Only `bicep_curl` is generated, filmed from the side. The front-view-only rule `elbow_flare` is therefore "cannot judge".

The D13 metrics use the metric names, units and descriptions from D13's registry, and agree with the rest of the rep. `rom_deg` = `max_elbow − min_elbow`. `tempo_eccentric_sec` = the rule check's `eccentric_sec`, so a rep flagged `eccentric_fast` has a short eccentric. The two tempo phases fit inside the rep. Peak velocity falls through the set. `lr_diff_deg` is `null` with `null_reason: view_not_front`, because D13 only computes it from the front. The metrics use their own random stream, so adding them did not change any count or error.

## Numbers

| user | level | training days | sets | reps |
|---|---|---|---|---|
| demo_novice | beginner | 4 | 10 | 76 |
| demo_injured | intermediate | 12 | 38 | 376 |
| demo_advanced | advanced | 23 | 82 | 851 |

`flags / rep` = sum of `top_errors[].count` ÷ `reps`. It is computed here, not returned by the API. Bicep curl from the side has exactly 3 observable rules, so the top 3 is the full total. A rep flagged by 2 rules counts twice, so the value can be above 1. `eccentric s` and `lr diff °` are the API's `metrics.tempo_eccentric_sec` and `metrics.lr_diff_deg` (mean over the week's counted reps).

### demo_novice (mock)

| week_start | sessions | sets | reps | flags / rep | eccentric s | lr diff ° | top_errors |
|---|---|---|---|---|---|---|---|
| 2026-11-16 | 1 | 2 | 17 | 1.12 | 1.02 | null | eccentric_fast 7, upper_arm_swing 7, trunk_swing 5 |
| 2026-11-23 | 1 | 3 | 21 | 0.90 | 1.31 | null | upper_arm_swing 9, eccentric_fast 5, trunk_swing 5 |
| 2026-11-30 | 1 | 3 | 23 | 0.57 | 1.15 | null | eccentric_fast 8, upper_arm_swing 4, trunk_swing 1 |
| 2026-12-07 | 1 | 2 | 15 | 0.27 | 1.32 | null | upper_arm_swing 2, eccentric_fast 1, trunk_swing 1 |

### demo_injured (mock)

| week_start | sessions | sets | reps | flags / rep | eccentric s | lr diff ° | top_errors |
|---|---|---|---|---|---|---|---|
| 2026-11-16 | 3 | 10 | 103 | 0.62 | 1.29 | null | eccentric_fast 23, trunk_swing 23, upper_arm_swing 18 |
| 2026-11-23 | 3 | 9 | 94 | 0.64 | 1.26 | null | trunk_swing 25, eccentric_fast 22, upper_arm_swing 13 |
| 2026-11-30 | 3 | 10 | 90 | 0.43 | 1.27 | null | eccentric_fast 18, trunk_swing 12, upper_arm_swing 9 |
| 2026-12-07 | 3 | 9 | 89 | 0.45 | 1.26 | null | eccentric_fast 20, upper_arm_swing 11, trunk_swing 9 |

### demo_advanced (mock)

| week_start | sessions | sets | reps | flags / rep | eccentric s | lr diff ° | top_errors |
|---|---|---|---|---|---|---|---|
| 2026-11-16 | 6 | 23 | 237 | 0.15 | 1.42 | null | eccentric_fast 14, trunk_swing 12, upper_arm_swing 9 |
| 2026-11-23 | 6 | 22 | 220 | 0.19 | 1.39 | null | eccentric_fast 22, trunk_swing 11, upper_arm_swing 8 |
| 2026-11-30 | 6 | 21 | 224 | 0.15 | 1.4 | null | eccentric_fast 17, trunk_swing 10, upper_arm_swing 6 |
| 2026-12-07 | 5 | 16 | 170 | 0.14 | 1.35 | null | eccentric_fast 12, upper_arm_swing 8, trunk_swing 4 |

### API response time

50 calls per row after 1 warm-up, one keep-alive connection, measured from the client on the same machine. `sessions` was called with `?limit=200`; `weekly` with `?weeks=4`. The machine was shared (load average about 12 on 12 CPUs), so these are upper bounds for this machine.

| user | endpoint | rows | median (ms) | p95 (ms) | max (ms) |
|---|---|---|---|---|---|
| demo_novice | sessions | 10 | 1.3 | 2.3 | 4.4 |
| demo_novice | weekly | 4 | 14.5 | 36.3 | 41.1 |
| demo_injured | sessions | 38 | 1.4 | 2.8 | 4.1 |
| demo_injured | weekly | 4 | 61.5 | 117.8 | 148.2 |
| demo_advanced | sessions | 82 | 1.6 | 2.3 | 2.6 |
| demo_advanced | weekly | 4 | 111.5 | 185.9 | 210.9 |

An earlier run (10:19, commit `bcd4f8c`, sessions without metrics, median 17.5 KB, machine load not recorded) gave weekly medians of 8.2 / 33.4 / 67.3 ms. The difference comes from the larger session files and the machine load. This run does not separate the two.

## Conclusion

**Mock data carries the weekly page for counts, errors and eccentric tempo. The left-right difference chart needs front-view data.**

What works:

- Each of the 3 users gets 4 non-empty weeks with workouts, sets, reps, the top 3 flagged rules and the mean eccentric tempo. The three users look clearly different: 1 day a week, 3 days, and 5 to 6 days. Switching between them in a demo shows different pages.
- The history list returns every set newest first, with `workout_date` and `set_index`, so the history page can group sets by day.
- Every file and API response passes the contract, and every file says mock.
- The data is reproducible. The same `--users/--weeks/--seed/--end` gives byte-identical files.

What is missing or needs care:

1. **Left-right difference is always null.** `lr_diff_deg` is only computed from the front (D13). The mock is filmed from the side, like the real bicep curl videos, so the weekly page must show "needs a front view" instead of an empty chart. A demo of that chart needs front-view sets.
2. **Raw counts mislead.** The advanced user has more flagged reps per week than the novice in absolute terms, because they do far more reps (e.g. eccentric_fast 12–22 vs 1–8). The page should show `count / reps` (flags per rep) rather than raw counts. The frontend can compute this from fields already in `WeeklyStats`.
3. **Weekly cost grows with sets.** `weekly` reads every set's report and session file in the window, about 1.4 ms per set in this run (112 ms for 82 sets, on a loaded machine). Fine for 4 weeks. On a Pi 5 it will be slower (not measured). A long window (`weeks=52`) for a heavy user may need a cached summary.
4. **Dates move with time.** The weekly window ends at today's week (the server's date, or one day later if the newest set is already dated tomorrow, e.g. a UTC server and a +08:00 user on Monday morning). Mock data has to be regenerated with `--end <demo date>` (default today) shortly before a demo, or the newest weeks will be empty.
5. **Other parts of the demo are not covered.** Only bicep curl is generated. Rest advice is null (D5a3). `GET /api/sessions/{id}/report` returns 200 for mock sessions in this stack and passes `api:check`.
6. **Mock reports were not checked by the verifier.** mockgen writes the `verifier` fields as `verified` itself. Their `evidence` rows point at `eccentric_sec` and `upper_arm_range_deg`, which the contract's rep row does not carry (the contract example `report/all_verified.json` does the same). The real C5 evidence check would mark those claims `contradicted`. Do not use the mock reports to test or demo the verifier.
7. **The eccentric tempo trend is noisy.** The novice's weekly mean goes 1.02 → 1.31 → 1.15 → 1.32 s. It follows the share of reps flagged `eccentric_fast` that week, not a smooth curve. That is fine for drawing the chart, but it is made-up data and must not be read as progress.
