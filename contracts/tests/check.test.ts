/**
 * 讓 `npm test` 也跑 `npm run check`：CI 的 contracts job 只跑 test，check（範例全過、壞檔全擋、匯出檔是最新）要靠這條。
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { join } from "node:path";
import { test } from "node:test";

test("npm run check 結束碼 0（範例全過、壞檔照預期原因被擋、匯出檔與範例清單是最新）", () => {
  const root = join(import.meta.dirname, "..");
  const r = spawnSync(process.execPath, [join(root, "scripts", "check.ts")], { cwd: root, encoding: "utf8" });
  const fails = r.stdout.split("\n").filter((l) => l.startsWith("FAIL") || l.startsWith("check:"));
  assert.equal(r.status, 0, `check 結束碼 ${r.status}\n${fails.join("\n")}\n${r.stderr}`);
});
