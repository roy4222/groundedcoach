/**
 * npm run validate -- <名字> <檔案>：用合約驗一個 JSON 檔（含 JSON Schema 驗不到的跨欄位規則）。
 * <名字>：README 對照表左欄（session、job_status、event、…），或 schema 名（例 ProgressEventList）。
 * <檔案>：相對執行 npm 的目錄（npm 會設 INIT_CWD），所以從 repo 根目錄跑可以寫 contracts/fixtures/...。
 * 結束碼：0 通過；1 不符合合約；2 用法錯誤（名字不認得、檔案不存在、不是 JSON）。
 */
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import type { z } from "zod";
import { formatIssues, loadConcepts, parse, readJson } from "./lib.ts";

const [name, file] = process.argv.slice(2);
const usage = (msg: string) => {
  console.error(`validate: ${msg}\n用法：npm --prefix contracts run validate -- <名字> <檔案>`);
  process.exit(2);
};
if (!name || !file) usage("要給名字和檔案");

const known: Record<string, z.ZodType> = {};
for (const c of await loadConcepts()) {
  for (const [n, s] of Object.entries(c.schemas)) known[n] = s;
  for (const [alias, n] of Object.entries(c.contractNames)) known[alias] = c.schemas[n] as z.ZodType;
}
const schema = known[name as string];
if (!schema) usage(`不認得「${name}」；認得的有：${Object.keys(known).sort().join(", ")}`);

const path = resolve(process.env.INIT_CWD ?? process.cwd(), file as string);
if (!existsSync(path)) usage(`找不到檔案 ${path}`);
let data: unknown;
try {
  data = readJson(path);
} catch (e) {
  usage(`不是合法 JSON：${(e as Error).message}`);
}
const r = parse(schema as z.ZodType, data);
if (r.success) {
  console.log(`PASS  ${file} (${name})`);
  process.exit(0);
}
console.log(`FAIL  ${file} (${name})`);
for (const x of formatIssues(r.error)) console.log(`      ${x}`);
process.exit(1);
