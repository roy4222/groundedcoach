/**
 * npm run mock:assets：用 ffmpeg 產生 mock 的測試影片 mock/assets/pattern.mp4（彩條＋計時，3 秒、320×240、無聲）。
 * 影片不進 repo（公開前掃描擋所有影片副檔名，PM 12/11 決定不改掃描器）；mock 啟動時發現沒有會自動跑這個。
 * 結束碼：0 產生了或已經有；1 沒有 ffmpeg 或產生失敗（mock 照樣能跑，只是取影片回 404）。
 */
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { ROOT } from "../scripts/lib.ts";

export const ASSETS = join(ROOT, "mock", "assets");

export function makeAssets(): boolean {
  const out = join(ASSETS, "pattern.mp4");
  mkdirSync(ASSETS, { recursive: true });
  const r = spawnSync(
    "ffmpeg",
    ["-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=15",
     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out],
    { stdio: "inherit" },
  );
  if (r.error || r.status !== 0 || !existsSync(out)) {
    console.error(`mock:assets: 產生不了 ${out}（${r.error ? "找不到 ffmpeg" : `ffmpeg 結束碼 ${r.status}`}）；取影片的端點會回 404`);
    return false;
  }
  console.log(`mock:assets: wrote ${out}`);
  return true;
}

if (process.argv[1] && resolve(process.argv[1]) === import.meta.filename) process.exit(makeAssets() ? 0 : 1);
