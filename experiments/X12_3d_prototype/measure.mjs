#!/usr/bin/env node
/**
 * X12：桌機 Chromium 量 3D 示範頁的更新率與循環秒數（ROY-653 步驟 3）。
 *
 *   node experiments/X12_3d_prototype/measure.mjs                    # 先 build，再開本機 vite preview 量
 *   node experiments/X12_3d_prototype/measure.mjs --no-build         # 用現有的 src/web/dist
 *   node experiments/X12_3d_prototype/measure.mjs --url https://…    # 量別的站（例如部署站），不 build、不開 server
 *   選項：--seconds 30（量幾秒）--throttle 4（CPU 節流倍數）--warmup 3（開始計時前先跑幾秒）
 *         --mode demo|error  --dpr 3（裝置畫素比；引擎上限 2）--port 5197
 *
 * 開 `/preview?move=bicep_curl&fps=1`，暖機後按「重新計時」，等 --seconds 秒，讀示範頁 fps 面板的 data-*。
 * 要先在 src/web 跑過 `npm ci` 與 `npx playwright install chromium`。
 * 結束碼：0 量到（不論有沒有達標，達標與否印在最後）；1 量不到（頁面沒出來、server 起不來）。
 */
import { spawn, spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const repoRoot = fileURLToPath(new URL('../../', import.meta.url));
const webDir = fileURLToPath(new URL('../../src/web/', import.meta.url));
// Playwright 裝在前端的 node_modules，從那裡載。
const { chromium } = createRequire(`${webDir}package.json`)('@playwright/test');

const { values: opt } = parseArgs({
  options: {
    url: { type: 'string' },
    'no-build': { type: 'boolean', default: false },
    seconds: { type: 'string', default: '30' },
    throttle: { type: 'string', default: '4' },
    warmup: { type: 'string', default: '3' },
    mode: { type: 'string', default: 'demo' },
    dpr: { type: 'string', default: '3' },
    port: { type: 'string', default: '5197' },
  },
});
const seconds = Number(opt.seconds);
const throttle = Number(opt.throttle);
const warmup = Number(opt.warmup);
const dpr = Number(opt.dpr);
if (![seconds, throttle, warmup, dpr].every((n) => Number.isFinite(n) && n > 0) || !['demo', 'error'].includes(opt.mode)) {
  console.error('參數不對：--seconds、--throttle、--warmup、--dpr 要是正數，--mode 是 demo 或 error');
  process.exit(1);
}

/** 暫定目標（ROY-598 9C，寫明是暫定）。 */
const TARGET = { normalFps: 55, lowPowerFps: 28, loopErrorPct: 5 };

let server = null;
/** server 開在自己的程序群組裡，整組一起關（只關 server 的父程序會留下孤兒，佔著埠和輸出）。 */
function stopServer() {
  if (!server || server.exitCode !== null) return;
  try {
    process.kill(-server.pid, 'SIGTERM');
  } catch {
    // 已經結束了
  }
}
process.on('exit', stopServer);
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    stopServer();
    process.exit(1);
  });
}

async function waitFor(url, ms) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    try {
      if ((await fetch(url)).ok) return true;
    } catch {
      // server 還沒起來
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  return false;
}

let base = opt.url?.replace(/\/$/, '');
if (!base) {
  if (!opt['no-build']) {
    console.log('$ npm --prefix src/web run build');
    const build = spawnSync('npm', ['--prefix', webDir, 'run', 'build'], { stdio: ['ignore', 'ignore', 'inherit'] });
    if (build.status !== 0) {
      console.error(`build 失敗（結束碼 ${build.status}）`);
      process.exit(1);
    }
  }
  base = `http://localhost:${opt.port}`;
  console.log(`$ node_modules/.bin/vite preview --port ${opt.port} --strictPort（在 src/web）`);
  server = spawn(`${webDir}node_modules/.bin/vite`, ['preview', '--port', opt.port, '--strictPort'], {
    cwd: webDir,
    stdio: ['ignore', 'ignore', 'inherit'],
    detached: true,
  });
  if (!(await waitFor(`${base}/`, 60_000))) {
    console.error(`${base} 60 秒內沒起來（埠被占用就換 --port）`);
    process.exit(1);
  }
}

const browser = await chromium.launch();
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: dpr });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: throttle });

  const url = `${base}/preview?move=bicep_curl&fps=1${opt.mode === 'error' ? '&mode=error' : ''}`;
  await page.goto(url);
  const panel = page.getByTestId('fps-panel');
  await panel.waitFor({ timeout: 60_000 });
  const gpu = await page.evaluate(() => {
    const gl = document.createElement('canvas').getContext('webgl2');
    const info = gl?.getExtension('WEBGL_debug_renderer_info');
    return info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : (gl?.getParameter(gl.RENDERER) ?? 'no WebGL');
  });
  const browserVersion = browser.version();

  await page.waitForTimeout(warmup * 1000);
  await panel.getByRole('button').click();
  await page.waitForTimeout(seconds * 1000);
  const read = async (name) => panel.getAttribute(`data-${name}`);
  const avgFps = Number(await read('avg-fps'));
  const loopSec = (await read('loop-sec')) || null;
  const targetSec = Number(await read('target-sec'));
  const loopErrorPct = (await read('loop-error-pct')) || null;
  const loops = Number(await read('loops'));
  const elapsed = Number(await read('elapsed-sec'));
  const commit = spawnSync('git', ['rev-parse', '--short', 'HEAD'], { cwd: repoRoot, encoding: 'utf8' }).stdout.trim();
  const dirty = spawnSync('git', ['status', '--porcelain'], { cwd: repoRoot, encoding: 'utf8' }).stdout.trim() ? '+dirty' : '';

  console.log('');
  console.log(`url            ${url}`);
  console.log(`browser        Chromium ${browserVersion} headless, viewport 390x844, deviceScaleFactor ${dpr}`);
  console.log(`webgl          ${gpu}`);
  console.log(`cpu throttle   ${throttle}x`);
  console.log(`commit         ${commit}${dirty}`);
  console.log(`measured       ${elapsed.toFixed(1)} s after ${warmup} s warm-up, mode ${opt.mode}`);
  console.log(`avg fps        ${avgFps.toFixed(1)}`);
  console.log(`loop sec       ${loopSec ?? 'n/a'} (target ${targetSec}, ${loops} loops)`);
  console.log(`loop error     ${loopErrorPct === null ? 'n/a' : `${loopErrorPct}%`}`);
  const fpsOk = avgFps >= TARGET.normalFps;
  const loopOk = loopErrorPct !== null && Number(loopErrorPct) < TARGET.loopErrorPct;
  console.log(
    `vs tentative   fps >= ${TARGET.normalFps}: ${fpsOk ? 'yes' : 'no'}; loop error < ${TARGET.loopErrorPct}%: ${loopOk ? 'yes' : 'no'}` +
      '（桌機數字不能當手機數字）',
  );
} finally {
  await browser.close();
  stopServer();
}
