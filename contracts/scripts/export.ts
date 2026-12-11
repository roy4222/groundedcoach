/**
 * npm run export：把 src/<概念>.ts 的 schemas 匯出成 schema/<概念>.schema.json（JSON Schema draft 2020-12）。
 * 輸出固定（同樣的 src 產生同樣的位元組），所以 `git diff --exit-code contracts/schema` 可以當檢查。
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { relative } from "node:path";
import { buildManifest, buildSchemaFile, loadConcepts, MANIFEST_PATH, ROOT, SCHEMA_DIR, schemaFilePath } from "./lib.ts";

mkdirSync(SCHEMA_DIR, { recursive: true });
const concepts = await loadConcepts();
for (const c of concepts) {
  const out = schemaFilePath(c);
  writeFileSync(out, buildSchemaFile(c));
  console.log(`wrote ${relative(ROOT, out)}（${Object.keys(c.schemas).join("、")}）`);
}
writeFileSync(MANIFEST_PATH, buildManifest(concepts));
console.log(`wrote ${relative(ROOT, MANIFEST_PATH)}（範例清單）`);
