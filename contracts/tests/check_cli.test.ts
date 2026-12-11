/**
 * 前端 CI（web.yml 的 contracts job）只跑 typecheck 和 test：把 `npm run check` 也包成一條測試，
 * 範例檔全過、壞例子全擋、匯出的 schema 沒漂移，每個動到 contracts/ 的 PR 都會驗。
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { join } from "node:path";
import { test } from "node:test";

test("check 綠：範例全過、壞例子被擋的原因對、schema 沒漂移", () => {
  const r = spawnSync(process.execPath, [join(import.meta.dirname, "..", "scripts", "check.ts")], { encoding: "utf8" });
  assert.equal(r.status, 0, `${r.stdout}\n${r.stderr}`);
  assert.match(r.stdout, /check: \d+ PASS, \d+ BLOCKED, 0 FAIL/);
});
