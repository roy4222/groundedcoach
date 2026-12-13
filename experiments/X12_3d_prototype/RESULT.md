# X12_3d_prototype: Does the curl 3D demo run smoothly on phones, at the right speed, with small files?

## Question

ROY-598 9C X12 asks three things about the chibi 3D demo (ROY-653, biceps curl):

1. Does the style look close to the reference (Repio)?
2. Does it run smoothly on the two demo phones, and does one loop still take `loop_sec` when iOS Low Power
   Mode caps the screen at 30 updates per second?
3. Is each motion JSON smaller than 5 KB?

Tentative targets (ROY-598 marks them as tentative): normal mode **≥ 55 fps**; Low Power Mode **≥ 28 fps**
with loop-time error **< 5 %**; each motion file **< 5120 bytes**. If a phone misses a target, lower the
pixel-ratio cap and the number of outlined parts, measure again, and record both runs.

## Setup

| Item | Value |
|---|---|
| machine | Desktop runs: shared cloud VM, 12 vCPU, **no GPU** (WebGL through the SwiftShader software renderer). Other jobs were running (load average 6–15 during the runs). Phones: TBD (see Numbers). |
| network | Desktop: `localhost` (`vite preview` of the production build). Phones: the deployed site (H7, ROY-616), not up yet. |
| versions | Chromium 160.0.8195.19 headless (Playwright 1.66.0), Node 22.23.3, three 0.187.0, React 19.3.1, Vite 8.4.2 |
| date | 2026-12-11 |
| commit | `893e4b7` (desktop runs, build listing). Screenshots: `893e4b7`. |

Commands, copied exactly (from the repo root):

```bash
node experiments/X12_3d_prototype/measure.mjs                       # builds, then demo mode, device scale 3
node experiments/X12_3d_prototype/measure.mjs --no-build --mode error
node experiments/X12_3d_prototype/measure.mjs --no-build --dpr 1    # pixel ratio 1 instead of the cap of 2
npm --prefix src/web run build
node src/web/scripts/check-initial-bundle.ts
wc -c motions/*.json
npm --prefix src/web test -- src/preview --silent=false             # 30 vs 60 updates per second, simulated
```

`measure.mjs` opens `/preview?move=bicep_curl&fps=1` in a 390×844 viewport, throttles the CPU 4×, runs 3 s,
presses "Restart timing", waits 30 s and reads the numbers the page shows. On a phone, the same page shows
the same numbers on screen.

How to measure on a phone (Boss or a teammate, about 10 minutes):

1. Open `<deployed site>/preview?move=bicep_curl&fps=1`. Note the deployed commit.
2. Wait 3 s, press **Restart timing**, keep the screen on for 30 s, screenshot the panel.
3. Turn on Low Power Mode (iPhone) or Battery Saver (Android), reload, repeat step 2.
4. Paste into the phone table below: model, OS and browser version (the panel shows the user agent),
   mode, average fps, loop seconds, loop error, date, commit.

## Numbers

### Phones (the numbers that answer the question)

| Phone | OS / browser version | Mode | Avg fps | Loop s (target 3) | Loop error % | Date | Commit |
|---|---|---|---|---|---|---|---|
| Demo phone 1 | TBD | normal | TBD | TBD | TBD | TBD | TBD |
| Demo phone 1 | TBD | low power | TBD | TBD | TBD | TBD | TBD |
| Demo phone 2 | TBD | normal | TBD | TBD | TBD | TBD | TBD |
| Demo phone 2 | TBD | low power | TBD | TBD | TBD | TBD | TBD |

TBD because the deployed site (H7, ROY-616) is not up yet, and only Boss or a teammate holds the two demo
phones. Desktop numbers below are **not** phone numbers.

### Desktop Chromium, 4× CPU throttle, software WebGL

| Run | Device scale (engine cap 2) | Mode | Measured s | Avg fps | Loop s (target 3) | Loops | Loop error % |
|---|---|---|---|---|---|---|---|
| 1 | 3 → 2 | demo | 29.7 | 50.2 | 2.9999 | 10 | 0.00 |
| 2 | 3 → 2 | error | 30.1 | 50.7 | 2.9980 | 10 | 0.07 |
| 3 | 1 | demo | 29.8 | 49.6 | 3.0092 | 10 | 0.31 |

Run 3 lowers the pixel ratio from 2 to 1; fps did not change, so on this machine the cost is not the pixel
count. The outlined-part count was not changed (no phone has missed a target yet).

### Simulated 30 vs 60 updates per second (unit test, no browser)

`playback.test.ts` drives the engine with timestamps 1/30 s and 1/60 s apart for 13 s:

| Updates per second | Loop s (target 3) | Loops | Avg fps |
|---|---|---|---|
| 30 | 3.0000 | 4 | 30.0 |
| 60 | 3.0000 | 4 | 60.0 |

The motion advances by elapsed time, not by frame count, so a 30 fps cap does not halve the speed.

### Files

| Item | Size | Source |
|---|---|---|
| `motions/bicep_curl.json` | 1025 bytes (limit 5120) | `wc -c motions/*.json` |
| `motions/motion.schema.json` | 6783 bytes | Same command. This is the format file, not a motion; the 5120 limit does not apply. |
| three bundle (`assets/engine-*.js`: three + engine) | 547.64 kB, **gzip 137.47 kB** | `npm --prefix src/web run build` |
| Home page initial bundle (`assets/index-*.js`) | 367.95 kB, gzip 114.44 kB, no three | build output + `check-initial-bundle.ts` (PASS) |

### Screenshots (`shots/`, own renders only)

| File | What |
|---|---|
| `side-by-side-own.png` | Demo and error version at the top of the rep (phase 0.5), same angle |
| `dev-demo-top.png`, `dev-error-top.png` | The two halves of the side-by-side image, full size |
| `preview-240-demo.png`, `preview-240-error.png` | `/preview` page on a 390×844 screen, 240×240 component |
| `preview-enlarged-error.png` | After one tap: the same canvas covering the screen |

Side-by-side with the reference style: posted on the Linear ticket ROY-653 only. The reference images
(Repio) are not ours and this repo will be public, so the PM decided (2026-12-11, on behalf of Boss) that
they stay on Linear and the repo keeps only our own screenshots.

## Conclusion

Answered so far: the motion file is 1025 bytes (well under 5 KB), and the loop time stays at 3 s whether the
engine gets 30 or 60 updates per second (simulated) and on throttled desktop Chromium (error ≤ 0.31 %). The
desktop reached about 50 fps with software WebGL under 4× throttling; that says nothing about phone GPUs.

Not answered yet: phone fps in normal and low-power mode (needs the deployed site and the two phones), and
whether the style is close enough to the reference (the side-by-side image on the ticket is for Boss to judge). Next: after H7 deploys, fill the phone table; if a phone misses 55 / 28 fps,
lower the pixel-ratio cap (engine option `maxPixelRatio`) and the outlined-part count, measure again and add rows.
