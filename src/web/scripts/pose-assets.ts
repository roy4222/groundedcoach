/**
 * 把瀏覽器端姿勢來源（src/lib/live/sources/）要的檔放進 src/web/public/pose/（ROY-761）。這些檔都不進 git（src/web/.gitignore）。
 *
 *   node src/web/scripts/pose-assets.ts                  wasm＋full（預設）
 *   node src/web/scripts/pose-assets.ts lite full        wasm＋指定的模型（heavy｜full｜lite）
 *   node src/web/scripts/pose-assets.ts --wasm-only      只放 wasm
 *   node src/web/scripts/pose-assets.ts full --sample    另外放範例片（Kimmerle 側面彎舉，CC BY）
 *
 * - wasm：從 node_modules/@mediapipe/tasks-vision/wasm 複製（版本跟 package-lock 一致），只放用得到的 vision_wasm_internal.{js,wasm}。
 * - 模型：先用 scripts/fetch_pose_models.sh 下載到 <模型資料夾>/mediapipe/，這裡比對同一份 sha256 後複製過來。
 *   模型資料夾：GC_MODEL_DIR；沒設用 <GC_DATA_DIR 或 repo/data>/models/models（同 groundedcoach.config，但不讀 .env）。
 * - 範例片：<GC_VIDEO_DIR 或 GC_DATA_DIR/test_videos>/ 底下的 Kimmerle 片（docs/standards/SOURCES.md，CC BY，要署名）。
 *   只放這支；同學的影片是私人的，不放。
 * - 部署：Workers 靜態資源單檔上限 25 MiB（https://developers.cloudflare.com/workers/platform/limits/#static-assets）。
 *   wasm、full、lite 放得下；heavy（29.2 MiB）放不下，只給本機比較用，部署前要拿掉。
 * 結束碼：0 就緒；1 找不到檔或 sha256 不對；2 用法錯誤。
 */
import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, readFileSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = fileURLToPath(new URL('..', import.meta.url));
const repo = resolve(web, '../..');
const out = join(web, 'public/pose');
const SIZES = ['lite', 'full', 'heavy'];
const SAMPLE = 'bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4';
const DEPLOY_LIMIT = 25 * 2 ** 20;

const args = process.argv.slice(2);
const flags = args.filter((a) => a.startsWith('--'));
const sizes = args.filter((a) => !a.startsWith('--'));
if (flags.some((f) => f !== '--wasm-only' && f !== '--sample') || sizes.some((s) => !SIZES.includes(s))) {
  console.error('usage: node src/web/scripts/pose-assets.ts [lite|full|heavy ...] [--wasm-only] [--sample]');
  process.exit(2);
}
if (sizes.length === 0 && !flags.includes('--wasm-only')) sizes.push('full');

const env = (name: string) => process.env[name]?.replace(/^~(?=\/|$)/, homedir()) || undefined;
const dataDir = env('GC_DATA_DIR') ?? join(repo, 'data');

function copy(from: string, to: string) {
  mkdirSync(dirname(to), { recursive: true });
  copyFileSync(from, to);
  const bytes = statSync(to).size;
  const note = bytes > DEPLOY_LIMIT ? '; over the 25 MiB Workers asset limit: local only, remove before deploy' : '';
  console.log(`ok: ${to} (${(bytes / 2 ** 20).toFixed(1)} MiB${note})`);
}

let rc = 0;
const fail = (msg: string) => {
  console.error(`pose-assets: ${msg}`);
  rc = 1;
};

const wasmDir = join(web, 'node_modules/@mediapipe/tasks-vision/wasm');
for (const f of ['vision_wasm_internal.js', 'vision_wasm_internal.wasm']) {
  if (existsSync(join(wasmDir, f))) copy(join(wasmDir, f), join(out, 'wasm', f));
  else fail(`missing ${join(wasmDir, f)}: run npm --prefix src/web ci first`);
}

// sha256 只有一份：讀 fetch_pose_models.sh 釘的值
const pins = new Map(
  [...readFileSync(join(repo, 'scripts/fetch_pose_models.sh'), 'utf8').matchAll(/^\s*(\w+)\)\s+echo "\S+ \S+ ([0-9a-f]{64}) \d+"/gm)].map(
    (m) => [m[1], m[2]],
  ),
);
const modelDir = join(env('GC_MODEL_DIR') ?? join(dataDir, 'models/models'), 'mediapipe');
for (const size of sizes) {
  const from = join(modelDir, `pose_landmarker_${size}.task`);
  if (!existsSync(from)) {
    fail(`missing ${from}: run scripts/fetch_pose_models.sh ${size} first (or set GC_MODEL_DIR)`);
    continue;
  }
  const sha = createHash('sha256').update(readFileSync(from)).digest('hex');
  if (sha !== pins.get(size)) fail(`sha256 mismatch for ${from}: got ${sha}, want ${pins.get(size)}`);
  else copy(from, join(out, 'models', `pose_landmarker_${size}.task`));
}

if (flags.includes('--sample')) {
  const from = join(env('GC_VIDEO_DIR') ?? join(dataDir, 'test_videos'), SAMPLE);
  if (existsSync(from)) copy(from, join(out, 'samples', basename(SAMPLE)));
  else fail(`missing ${from} (set GC_VIDEO_DIR or GC_DATA_DIR)`);
}
process.exit(rc);
