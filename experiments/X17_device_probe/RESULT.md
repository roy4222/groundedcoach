# X17_device_probe: what the two demo phones can do (recording format, gallery pick, screen wake, speech vs camera)

> Status 2026-12-11 (ROY-625): the probe page `/probe`, its automated check and a desktop browser emulation are done.
> **Every real-phone cell is `TBD`: nobody has run the two demo phones yet.**
> The emulation numbers come from desktop browsers, not phones. Do not use them as phone results.

## Question

Four behaviours decide how capture (D8a6), voice coaching (D8d5) and the rest timer work on the two demo phones. The main phone is Android Chrome and the backup is iPhone Safari.

1. **Recording format.** What does MediaRecorder produce for a 5 s clip? Can the page read the clip back (size, width × height, orientation)? The capture plan assumes mp4, so a phone that cannot record mp4 is a conflict.
2. **Gallery pick.** What does `<input type="file" accept="video/*">` hand over (`file.type`, extension, size, resolution)? There is no current official description of what iOS returns.
3. **Screen wake.** Does the Screen Wake Lock keep the screen on? Does it still work with iPhone Low Power Mode on?
4. **Speech vs camera.** The camera is on and the microphone is off. Does `speechSynthesis.speak` (or playing a sound) mute or freeze the camera track? WebKit bug 218815 says speaking mutes the getUserMedia track on iOS. Reports from 2026 say this came back on iOS 27.0–27.2. The only workaround in that bug is to stop the track and call getUserMedia again. Only one earlier report tested the camera without the microphone.

Also recorded, for information only: `requestVideoFrameCallback`, `RTCPeerConnection` and its video codecs.

## Setup

| Item | Phone A: Android Chrome | Phone B: iPhone Safari | Emulation (desktop) |
|---|---|---|---|
| machine | TBD (model) | TBD (model) | Mac mini M4 (`Mac16,10`), macOS 26.2 |
| versions | TBD (Android, Chrome) | TBD (iOS, Safari) | Playwright 1.66.0: Chromium 160.0.8195.19 headless, WebKit 27.2 (Playwright build 2405, macOS port). Node 22.23.3 |
| network | TBD | TBD | n/a (local dev server; nothing leaves the machine) |
| date | TBD | TBD | 2026-12-11 |
| commit | TBD (commit of the deployed site, H7) | TBD | `dfb9c47` |
| page | H7 deploy site, `/probe` | H7 deploy site, `/probe` | local dev server, `/probe` |

Commands, copied exactly:

```bash
# 1. Automated check: Chromium with a fake camera (it also runs in CI with the other e2e tests)
npm --prefix src/web run e2e -- e2e/probe.spec.ts

# 2. Desktop emulation in Chromium and WebKit; writes emulated-chromium.json and emulated-webkit.json here
npx --prefix src/web playwright install chromium webkit
npm --prefix src/web run dev -- --port 5188 --strictPort              # terminal 1
node experiments/X17_device_probe/emulate.mjs http://localhost:5188   # terminal 2

# 3. Real phones: a person opens <H7 deploy site>/probe on each phone (see "Test plan" below)
```

Inputs:

- The front camera, video only. The page never asks for the microphone.
- One gallery video per phone, recorded with the phone's own camera app (see the test plan).
- The emulation uses Chromium's fake camera, WebKit's mock camera, and a 1 s H.264 mp4 drawn on a canvas.
- No video is committed. The page uploads nothing.

## Test plan for the real phones

Who: Boss or a team member holding the two demo phones. About 10 minutes per phone.

**Before you start, on each phone**

- Charge the battery above 50 %. Write down the network (for example `home Wi-Fi 5 GHz` or `4G`).
- Set auto-lock to 30 seconds. iPhone: Settings > Display & Brightness > Auto-Lock. Android: Settings > Display > Screen timeout.
- Record a video of about 10 s with the phone's own camera app, holding the phone upright (portrait). On the iPhone, also write down Settings > Camera > Formats (`High Efficiency` or `Most Compatible`).
- Write down the phone model and OS version (iPhone: Settings > General > About; Android: Settings > About phone). Write down the browser version too (Chrome: ⋮ > Settings > About Chrome; on iPhone, Safari's version is the iOS version).
- iPhone: turn Low Power Mode off for the first run.

**Steps on each phone** (use the default browser: Chrome on Android, Safari on iPhone)

1. Open `<deploy site>/probe`. For Chinese, switch the language on the Settings page first.
2. In "Phone and setting", type the phone and the setting, for example `Pixel 8, normal` or `iPhone 15, normal`.
3. Tap **Pick a video from the gallery** and choose the video you just recorded (on iPhone, choose "Photo Library"). The row "Video from the gallery" now shows a label.
4. Tap **Run all**. Allow the camera when asked. Keep the page open and the phone still for about 20 s, until the page says "Done". You should hear a short beep, then a voice saying "Keep your elbows close to your body."
5. While the voice speaks, watch the camera preview. Write down whether it froze or went black (`yes` or `no`).
6. After "Done", do not touch the phone for 60 s, which is longer than the 30 s auto-lock. Write down whether the screen stayed on, and the number in "Screen kept on for N s".
7. Tap **Copy results** and paste the text into the ticket. Take one screenshot of the page showing the list of checks.
8. iPhone only: turn on Low Power Mode (Settings > Battery), reload the page, and repeat steps 2–7. Type `iPhone 15, Low Power Mode on` (with your model) in step 2.

Then the agent saves each pasted result as `phone-android.json`, `phone-iphone.json` and `phone-iphone-lowpower.json` in this folder, and fills in the Numbers tables.

**What to record and how to judge each item**

| Item | Fields in the pasted result | Written down by hand | Pass when | If it fails |
|---|---|---|---|---|
| Recording format | `checks.recording`: `blobType`, `bytes`, `width`, `height`, `orientation`, `durationS`, `decodable`; `checks.recorderFormats.supported` | — | `blobType` starts with `video/mp4`, `decodable` is `true`, `durationS` is between 4 and 6 (or `null`), `bytes` > 0 | Report to the lead. Fix it in D8a6 (capture), e.g. accept webm or convert on the backend |
| Gallery pick | `checks.pick`: `type`, `extension`, `bytes`, `width`, `height`, `orientation`, `durationS`, `decodable` | iPhone camera format setting | `type` starts with `video/`, `decodable` is `true`, and `orientation` is `portrait` for the upright video | Report to the lead. Fix it in the upload ticket (e.g. `type` is `(empty)`, or the browser cannot read the file) |
| Screen wake | `checks.wakeLock`: `granted`, `heldSeconds`, `releasedByBrowser`, `error` | Did the screen stay on for 60 s untouched? | `granted` is `true` **and** the screen stayed on | The rest timer must not count on Wake Lock for that phone and mode. Tell the user to raise auto-lock instead |
| Speech vs camera | `checks.speechVsCamera`: `speech`, `speechStarted`, `events`, `framesBefore1s`, `framesDuring`, `framesAfter1s`, `cameraKeptRunning`, `reopenFramesIn1s` | Did the preview freeze while it spoke? | `speech` is `end`, `cameraKeptRunning` is `true`, and the preview did not freeze | D8d5: if `reopenFramesIn1s` > 0, reopen the camera after each spoken line. Otherwise use the sound path below, or no voice on that phone |
| Sound vs camera | `checks.audioVsCamera`: `audio`, `events`, `cameraKeptRunning` | Did you hear the beep? | `audio` is `end` and `cameraKeptRunning` is `true` | D8d5 cannot use pre-recorded clips on that phone either |
| Frame callback | `checks.videoFrameCallback`: `status`, `callbacksIn2s` | — | For information. `ok` with a count > 0 means per-frame timing works | — |
| WebRTC | `checks.peerConnection`: `status`, `videoCodecs` | — | For information. The real connection test is D8d4 | — |

`heldSeconds` after a release is an upper bound. When the phone locks anyway, the page only handles the release after you unlock it. The hand note "screen stayed on for 60 s" decides the Screen wake item.

The page's labels follow the same rules: **Problem** for a fail, **Can't tell** when the API is missing or the sound or speech never finished, **Ran** otherwise. The table above decides; the labels are a quick view.

If `speech` is `timeout` and `speechStarted` is `false`, the phone never started speaking. That says nothing about the camera: write it down and run the page once more.

## Numbers

Every real-phone cell is `TBD`, because the phones have not been run. Running them needs the H7 HTTPS deploy site (ROY-616, not done on 2026-12-11) and a person with the two phones.

The emulation rows ran in Playwright on a Mac: **browser emulation, not a real phone.** They only show which APIs each engine has. They say nothing about the iOS audio session, Low Power Mode or the phones' gallery pickers.

### Recording (5 s, front camera, no microphone)

| Run | requested | produced (`blobType`) | size (bytes) | w × h (px) | orientation | duration (s) | decodable |
|---|---|---|---|---|---|---|---|
| Android Chrome | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| iPhone Safari | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| iPhone Safari, Low Power Mode | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| Emulation: Chromium 160, fake camera | `video/mp4;codecs=avc1` | `video/mp4;codecs=avc1` | 188633 | 1280 × 720 | landscape | 4.92 | true |
| Emulation: WebKit 27.2, mock camera | `video/mp4;codecs=avc1` | `video/mp4; codecs=avc1.42000a` | 658640 | 1280 × 720 | landscape | 4.98 | true |

Formats that `MediaRecorder.isTypeSupported` accepts:

| Run | supported | not supported |
|---|---|---|
| Android Chrome | TBD | TBD |
| iPhone Safari | TBD | TBD |
| Emulation: Chromium 160 | `video/mp4;codecs=avc1`, `video/mp4;codecs=avc1.42E01E`, `video/mp4`, `video/webm;codecs=vp9`, `video/webm;codecs=vp8`, `video/webm;codecs=h264`, `video/webm` | `video/mp4;codecs=hvc1` |
| Emulation: WebKit 27.2 | `video/mp4;codecs=avc1`, `video/mp4;codecs=avc1.42E01E`, `video/mp4`, `video/webm;codecs=vp9`, `video/webm;codecs=vp8`, `video/webm` | `video/mp4;codecs=hvc1`, `video/webm;codecs=h264` |

### Gallery pick

In the emulation, Playwright hands the file straight to the input. No gallery picker is involved, so those rows only show that the page can read an mp4.

| Run | iPhone camera format | `file.type` | extension | size (bytes) | w × h (px) | orientation | duration (s) | decodable |
|---|---|---|---|---|---|---|---|---|
| Android Chrome | n/a | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| iPhone Safari | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| Emulation: Chromium 160 | n/a | `video/mp4` | mp4 | 6439 | 320 × 240 | landscape | 0.96 | true |
| Emulation: WebKit 27.2 | n/a | `video/mp4` | mp4 | 6439 | 320 × 240 | landscape | 0.99 | true |

### Screen wake

| Run | `granted` | error | screen stayed on 60 s untouched (by hand) | "Screen kept on for N s" (s) |
|---|---|---|---|---|
| Android Chrome | TBD | TBD | TBD | TBD |
| iPhone Safari | TBD | TBD | TBD | TBD |
| iPhone Safari, Low Power Mode | TBD | TBD | TBD | TBD |
| Emulation: Chromium 160 headless | false | `NotAllowedError: Wake Lock permission request denied` | n/a | n/a |
| Emulation: WebKit 27.2 | false | `NotAllowedError: Permission was denied` | n/a | n/a |

### Speech and sound with the camera on

"Frames" counts `requestVideoFrameCallback` calls on the camera preview (`frameSource`). If a phone lacks that API, `frameSource` is `currentTime` and the counts are unreliable: a frozen live stream can still advance `currentTime`. Then trust `events` and the hand note instead. "During" covers the whole action, and its length is in brackets.

| Run | action | outcome | frames before (1 s) | frames during (ms) | frames after (1 s) | track events | camera kept running | frames after reopening (1 s) | preview froze (by hand) |
|---|---|---|---|---|---|---|---|---|---|
| Android Chrome | speech | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| Android Chrome | sound | TBD | TBD | TBD | TBD | TBD | TBD | n/a | n/a |
| iPhone Safari | speech | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| iPhone Safari | sound | TBD | TBD | TBD | TBD | TBD | TBD | n/a | n/a |
| iPhone Safari, Low Power Mode | speech | TBD | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| iPhone Safari, Low Power Mode | sound | TBD | TBD | TBD | TBD | TBD | TBD | n/a | n/a |
| Emulation: Chromium 160 | speech | `end` (started, 180 voices) | 11 | 31 (3210) | 10 | none | true | not needed | n/a |
| Emulation: Chromium 160 | sound | `end` | 11 | 16 (1692) | 10 | none | true | n/a | n/a |
| Emulation: WebKit 27.2 | speech | `end` (started, 68 voices) | 31 | 71 (2466) | 30 | none | true | not needed | n/a |
| Emulation: WebKit 27.2 | sound | `end` | 30 | 56 (1864) | 30 | none | true | n/a | n/a |

### Other APIs (for information)

| Run | `requestVideoFrameCallback` (calls in 2 s) | `RTCPeerConnection` video codecs |
|---|---|---|
| Android Chrome | TBD | TBD |
| iPhone Safari | TBD | TBD |
| Emulation: Chromium 160 | 22 | VP8, rtx, H264, AV1, VP9, red, ulpfec |
| Emulation: WebKit 27.2 | 60 | H264, rtx, H265, VP8, VP9, AV1, red, ulpfec |

Raw files in this folder:

- `emulated-chromium.json`, `emulated-webkit.json`: the emulation, commit `dfb9c47`.
- `phone-android.json`, `phone-iphone.json`, `phone-iphone-lowpower.json`: TBD (phones not run yet).
- Screenshots of the two phones: TBD.

## Conclusion

**Real phones: TBD.** The Question is not answered yet. The ticket's evidence is still missing: both phones' results, their screenshots and the deploy commit.

What the desktop emulation does show:

- Both engines have every API the page checks. Asked for `video/mp4;codecs=avc1`, both recorded H.264 mp4 that the page could read back. WebKit reports the codec as `avc1.42000a`.
- Both headless browsers refused the Wake Lock. The emulation therefore says nothing about Wake Lock on a phone.
- Neither desktop engine muted or stopped the camera while speaking or playing a sound. Bug 218815 is reported on iOS, so the iPhone run is the one that decides D8d5.

Limits: desktop engines with fake cameras. The 1280 × 720 landscape output is the fake camera's size; a phone held upright should give portrait.

Next:

1. Get the H7 deploy site (ROY-616).
2. A team member runs the test plan on both phones and pastes the three results and the screenshots into ROY-625.
3. The agent fills in the tables and commits the JSON and screenshots.
4. Any conflict goes to the lead and is fixed in D8a6 or D8d5, not here.
