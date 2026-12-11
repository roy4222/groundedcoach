/**
 * npm run api:list：從各概念的 `endpoints` 印出端點表（Markdown），再印錯誤代碼與 mock 情境。
 * 端點表只在程式裡有一份，api.md 不寫死，避免兩份漂移。
 */
import { ERROR_CODES } from "../src/errors.ts";
import { SCENARIOS } from "../mock/handler.ts";
import { loadConcepts } from "./lib.ts";

const concepts = await loadConcepts();
const rows = concepts.flatMap((c) => c.endpoints.map((ep) => ({ c: c.name, ep })));
rows.sort((a, b) => a.ep.path.localeCompare(b.ep.path) || a.ep.method.localeCompare(b.ep.method));

console.log("## 端點\n");
console.log("| 方法 | 路徑 | 成功 | 請求 | 回應 | 範例檔 | 說明 |");
console.log("|---|---|---|---|---|---|---|");
for (const { c, ep } of rows) {
  const resp = ep.response ?? `（${ep.content_type ?? "二進位"}）`;
  const fx = ep.fixtures.length ? ep.fixtures.map((f) => `\`${c}/${f}\``).join("、") : "—";
  const note = [ep.optional ? "選配" : "", ep.note ?? ""].filter(Boolean).join("；");
  console.log(`| ${ep.method} | \`${ep.path}\` | ${ep.status} | ${ep.request ?? "—"} | ${resp} | ${fx} | ${note} |`);
}
console.log(`\n共 ${rows.length} 個端點（概念：${concepts.filter((c) => c.endpoints.length).map((c) => c.name).join("、")}）`);

console.log("\n## 錯誤代碼（src/errors.ts）\n");
console.log("| code | HTTP | 什麼時候 |");
console.log("|---|---|---|");
for (const [code, e] of Object.entries(ERROR_CODES))
  console.log(`| \`${code}\` | ${e.status ?? "—（只在 JobStatus.error）"} | ${e.when} |`);

console.log("\n## mock 情境（?scenario=）\n");
for (const [k, v] of Object.entries(SCENARIOS)) console.log(`- \`${k}\`：${v}`);
