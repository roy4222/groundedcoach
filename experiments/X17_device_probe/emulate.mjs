// X17: run the /probe page in Playwright's Chromium and WebKit on a desktop.
// This is BROWSER EMULATION, NOT A REAL PHONE. It only tells us which APIs exist in each engine;
// real-phone behaviour (iOS audio session, Low Power Mode, gallery picker) must come from the phones.
//
// Usage (two terminals, from the repo root):
//   npm --prefix src/web run dev -- --port 5188 --strictPort
//   node experiments/X17_device_probe/emulate.mjs http://localhost:5188
// Needs: npm --prefix src/web ci; npx --prefix src/web playwright install chromium webkit
// Writes emulated-<browser>.json next to this file.
import { writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../src/web/package.json', import.meta.url))
const { chromium, webkit } = require('@playwright/test')
const base = process.argv[2]
if (!base) throw new Error('usage: node emulate.mjs <dev server URL>')

const ENGINES = {
  chromium: { type: chromium, launch: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] } },
  webkit: { type: webkit, launch: {} },
}

/** A 1-second H.264 mp4 made with Chromium's MediaRecorder from a canvas: the "gallery video" for every engine. */
async function makeClip() {
  const browser = await chromium.launch()
  const page = await browser.newPage()
  await page.goto(base)
  const b64 = await page.evaluate(async () => {
    const canvas = Object.assign(document.createElement('canvas'), { width: 320, height: 240 })
    const ctx = canvas.getContext('2d')
    const rec = new MediaRecorder(canvas.captureStream(30), { mimeType: 'video/mp4;codecs=avc1' })
    const chunks = []
    rec.ondataavailable = (e) => chunks.push(e.data)
    const stopped = new Promise((r) => (rec.onstop = r))
    let frame = 0
    const timer = setInterval(() => {
      ctx.fillStyle = frame++ % 2 ? '#c33' : '#33c'
      ctx.fillRect(0, 0, 320, 240)
    }, 33)
    rec.start()
    await new Promise((r) => setTimeout(r, 1000))
    rec.stop()
    await stopped
    clearInterval(timer)
    const bytes = new Uint8Array(await new Blob(chunks).arrayBuffer())
    // Convert in slices: spreading a large file at once exceeds the argument limit
    let text = ''
    for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
    return btoa(text)
  })
  await browser.close()
  return Buffer.from(b64, 'base64')
}

const clip = await makeClip()
for (const [name, { type, launch }] of Object.entries(ENGINES)) {
  const browser = await type.launch(launch)
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } })
  await context.grantPermissions(['camera']).catch((e) => console.warn(`${name}: grantPermissions failed: ${e.message}`))
  const page = await context.newPage()
  page.on('pageerror', (e) => console.warn(`${name}: pageerror: ${e.message}`))
  await page.goto(new URL('/probe', base).href)
  await page.getByTestId('probe-pick').setInputFiles({ name: 'clip.mp4', mimeType: 'video/mp4', buffer: clip })
  await page.locator('[data-check="pick"] [data-status]').waitFor({ timeout: 15_000 })
  await page.getByRole('textbox').fill(`Playwright ${name} ${browser.version()} on desktop (browser emulation, not a real phone)`)
  await page.getByRole('button', { name: 'Run all' }).click()
  await page.locator('[data-testid="probe"][data-phase="done"]').waitFor({ timeout: 90_000 })
  const json = await page.getByTestId('probe-json').textContent()
  const out = new URL(`emulated-${name}.json`, import.meta.url)
  writeFileSync(out, `${json}\n`)
  const statuses = Object.entries(JSON.parse(json).checks).map(([id, r]) => `${id}=${r.status}`)
  console.log(`${name} ${browser.version()}: ${statuses.join(' ')}`)
  await browser.close()
}
