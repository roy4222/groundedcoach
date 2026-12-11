/**
 * 檢查首頁的初始包不含 three（ROY-653：three 那一包壓縮後一百多 KB，要等 3D 畫面出現才載入）。
 *
 *   npm --prefix src/web run build
 *   node src/web/scripts/check-initial-bundle.ts            （在 repo 根目錄；Node 22.18 以上直接跑 .ts）
 *   node src/web/scripts/check-initial-bundle.ts <dist/client 的路徑>
 *
 * 做法：讀 build 輸出的 index.html，從 <script type="module"> 與 modulepreload 開始，
 * 順著每個 JS 檔的靜態 import／export…from 找出首頁一打開就會下載的檔（動態 import() 不算）。
 * three 的程式裡有一堆 "THREE.WebGLRenderer: …" 這種警告字串，用它認出 three 在哪個檔。
 * 結束碼：0 初始包沒有 three；1 有；2 找不到 build 輸出。
 */
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const THREE_MARKER = /THREE\.[A-Z][A-Za-z0-9]*:/;
/** 靜態 import／export…from：`import{a}from"./x.js"`、`import"./x.js"`、`export*from"./x.js"`。動態的 `import("./x.js")` 有括號，不會對到。 */
const STATIC_IMPORT = /\b(?:import|export)\s*(?:[^'"`();]*?\bfrom\s*)?["']([^"']+\.js)["']/g;

const dist = resolve(process.argv[2] ?? fileURLToPath(new URL('../dist/client', import.meta.url)));
const indexHtml = join(dist, 'index.html');
if (!existsSync(indexHtml)) {
  console.error(`找不到 ${indexHtml}：先跑 npm --prefix src/web run build`);
  process.exit(2);
}

const kb = (bytes: number) => `${(bytes / 1000).toFixed(2)} kB`; // 跟 vite build 的輸出一樣用 1000
const sizeOf = (file: string) => {
  const body = readFileSync(join(dist, file));
  return { raw: body.length, gzip: gzipSync(body).length };
};
/** 網址路徑（/assets/x.js、./x.js）換成 dist 底下的相對路徑。 */
const toFile = (from: string, ref: string) =>
  ref.startsWith('/') ? ref.slice(1) : join(from.includes('/') ? from.slice(0, from.lastIndexOf('/')) : '', ref);

const html = readFileSync(indexHtml, 'utf8');
const entries = [
  ...html.matchAll(/<script[^>]*type="module"[^>]*src="([^"]+)"/g),
  ...html.matchAll(/<link[^>]*rel="modulepreload"[^>]*href="([^"]+)"/g),
].map((m) => toFile('', m[1]));

const initial = new Set<string>();
const queue = [...entries];
while (queue.length > 0) {
  const file = queue.shift() as string;
  if (initial.has(file)) continue;
  initial.add(file);
  const code = readFileSync(join(dist, file), 'utf8');
  for (const m of code.matchAll(STATIC_IMPORT)) queue.push(toFile(file, m[1]));
}

const allJs = readdirSync(join(dist, 'assets'))
  .filter((f) => f.endsWith('.js'))
  .map((f) => `assets/${f}`)
  .sort();
const hasThree = (file: string) => THREE_MARKER.test(readFileSync(join(dist, file), 'utf8'));

console.log(`build 輸出：${dist}`);
console.log('首頁初始包（index.html 起，順著靜態 import）：');
let total = 0;
for (const file of [...initial].sort()) {
  const { raw, gzip } = sizeOf(file);
  total += gzip;
  console.log(`  ${file}  ${kb(raw)}  gzip ${kb(gzip)}${hasThree(file) ? '  ← 有 three' : ''}`);
}
console.log(`  合計 gzip ${kb(total)}`);
console.log('延後載入（打開才下載）：');
for (const file of allJs.filter((f) => !initial.has(f))) {
  const { raw, gzip } = sizeOf(file);
  console.log(`  ${file}  ${kb(raw)}  gzip ${kb(gzip)}${hasThree(file) ? '  ← three 那一包' : ''}`);
}

const leaked = [...initial].filter(hasThree);
if (leaked.length > 0) {
  console.log(`FAIL：首頁初始包含 three（${leaked.join('、')}）`);
  process.exit(1);
}
if (!allJs.some(hasThree)) console.log('注意：整個 build 都找不到 three（沒有頁面用到 3D？）');
console.log('PASS：首頁初始包不含 three');
