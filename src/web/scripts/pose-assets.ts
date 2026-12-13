/**
 * 把瀏覽器端姿勢來源（src/lib/live/sources/）要的檔放進 src/web/public/pose/（ROY-761）。都不進 git（src/web/.gitignore）。
 *
 *   node src/web/scripts/pose-assets.ts                  wasm＋lite＋full（預設；部署版只能放這兩個模型）
 *   node src/web/scripts/pose-assets.ts lite full        wasm＋指定的模型（heavy｜full｜lite）
 *   node src/web/scripts/pose-assets.ts --wasm-only      只放 wasm
 *   node src/web/scripts/pose-assets.ts full --sample    另外放範例片
 *
 * - wasm：從 node_modules/@mediapipe/tasks-vision/wasm 複製（跟 package-lock 同版），只放用得到的 vision_wasm_internal.{js,wasm}。
 * - 模型：先用 scripts/fetch_pose_models.sh 下載，這裡比對它釘的 sha256 再複製。
 *   來源：GC_MODEL_DIR，沒設用 <GC_DATA_DIR 或 repo/data>/models/models，底下的 mediapipe/（同 groundedcoach.config，但不讀 .env）。
 * - 範例片：只放 Kimmerle 側面彎舉（docs/standards/SOURCES.md，CC BY，要署名），從 GC_VIDEO_DIR 或 GC_DATA_DIR/test_videos。
 * - 部署：Workers 靜態資源單檔上限 25 MiB（https://developers.cloudflare.com/workers/platform/limits/#static-assets）。
 *   wasm 14.1、full 9.0、lite 5.5 MiB 放得下；heavy 29.2 MiB 放不下，只給本機，部署前要拿掉（預設不複製）。
 *   package.json 的 predeploy 跑 `pose-assets.ts --sample`（預設模型＋範例片），找不到檔就中止部署。
 * 結束碼：0 就緒；1 找不到檔或 sha256 不對；2 用法錯誤。
 */
import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, readFileSync, statSync } from 'node:fs';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = fileURLToPath(new URL('..', import.meta.url));
const repo = resolve(web, '../..');
const out = join(web, 'public/pose');
const SAMPLE = 'bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4';

const args = process.argv.slice(2);
const flags = args.filter((a) => a.startsWith('--'));
const sizes = args.filter((a) => !a.startsWith('--'));
if (flags.some((f) => f !== '--wasm-only' && f !== '--sample') || sizes.some((s) => !['lite', 'full', 'heavy'].includes(s))) {
  console.error('usage: node src/web/scripts/pose-assets.ts [lite|full|heavy ...] [--wasm-only] [--sample]');
  process.exit(2);
}
// 預設 lite＋full：npm run deploy 前（predeploy）跑的就是預設，heavy 放不進 Workers，要的人自己指定
if (sizes.length === 0 && !flags.includes('--wasm-only')) sizes.push('lite', 'full');
const dataDir = process.env.GC_DATA_DIR || join(repo, 'data');

let rc = 0;
const fail = (msg: string) => {
  rc = 1;
  console.error(`pose-assets: ${msg}`);
};
function copy(from: string, to: string) {
  if (!existsSync(from)) return fail(`missing ${from}`);
  mkdirSync(dirname(to), { recursive: true });
  copyFileSync(from, to);
  const mib = statSync(to).size / 2 ** 20;
  console.log(`ok: ${to} (${mib.toFixed(1)} MiB${mib > 25 ? '; over the 25 MiB Workers asset limit, local only' : ''})`);
}

const wasm = join(web, 'node_modules/@mediapipe/tasks-vision/wasm');
for (const f of ['vision_wasm_internal.js', 'vision_wasm_internal.wasm']) copy(join(wasm, f), join(out, 'wasm', f));

// sha256 只有一份：讀 fetch_pose_models.sh 釘的值
const fetchScript = readFileSync(join(repo, 'scripts/fetch_pose_models.sh'), 'utf8');
const pins = new Map([...fetchScript.matchAll(/^\s*(\w+)\)\s+echo "\S+ \S+ ([0-9a-f]{64}) \d+"/gm)].map((m) => [m[1], m[2]]));
const models = join(process.env.GC_MODEL_DIR || join(dataDir, 'models/models'), 'mediapipe');
for (const size of sizes) {
  const from = join(models, `pose_landmarker_${size}.task`);
  if (!existsSync(from)) {
    fail(`missing ${from}: run scripts/fetch_pose_models.sh ${size} first, or set GC_MODEL_DIR`);
    continue;
  }
  const sha = createHash('sha256').update(readFileSync(from)).digest('hex');
  if (sha !== pins.get(size)) fail(`sha256 mismatch for ${from}: got ${sha}, want ${pins.get(size)}`);
  else copy(from, join(out, 'models', basename(from)));
}

if (flags.includes('--sample')) copy(join(process.env.GC_VIDEO_DIR || join(dataDir, 'test_videos'), SAMPLE), join(out, 'samples', basename(SAMPLE)));
process.exit(rc);
