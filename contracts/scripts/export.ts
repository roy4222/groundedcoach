/**
 * npm run export：把 src/<概念>.ts 的 schemas 匯出成 schema/<概念>.schema.json（JSON Schema draft 2020-12）。
 * 輸出固定（同樣的 src 產生同樣的位元組），所以 `git diff --exit-code contracts/schema` 可以當檢查。
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { relative } from "node:path";
import { buildSchemaFile, loadConcepts, ROOT, SCHEMA_DIR, schemaFilePath } from "./lib.ts";

mkdirSync(SCHEMA_DIR, { recursive: true });
for (const c of await loadConcepts()) {
  const out = schemaFilePath(c);
  writeFileSync(out, buildSchemaFile(c));
  console.log(`wrote ${relative(ROOT, out)}（${Object.keys(c.schemas).join("、")}）`);
}
