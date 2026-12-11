/**
 * npm run check：
 * 1. 每個概念的範例檔：合法範例要過（PASS），invalid/ 的壞檔要被擋（BLOCKED），而且擋下原因要含 manifest 寫的字。
 * 2. fixtures/<概念>/ 底下每個 .json 都要列在 manifest；manifest 列的檔要存在；端點的範例檔要用端點的回應 schema。
 * 3. schema/<概念>.schema.json 要和 src 產生的一致（沒跑 export 或沒提交就紅）。
 * 結束碼：0 全部符合；1 有任何 FAIL。
 */
import { existsSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import {
  type Concept,
  buildManifest,
  buildSchemaFile,
  FIXTURES,
  formatIssues,
  listJson,
  loadConcepts,
  MANIFEST_PATH,
  parse,
  ROOT,
  readJson,
  schemaFilePath,
  schemaIndex,
} from "./lib.ts";

let fails = 0;
let passes = 0;
let blocked = 0;

function fail(what: string, lines: string[]) {
  fails++;
  console.log(`FAIL     ${what}`);
  for (const l of lines) console.log(`         ${l}`);
}

function checkConcept(c: Concept) {
  const dir = join(FIXTURES, c.name);
  const onDisk = new Set(listJson(dir));
  const listed = new Set(Object.keys(c.fixtures));

  for (const f of onDisk)
    if (!listed.has(f)) fail(`${c.name}/${f}`, [`沒有列在 src/${c.file} 的 fixtures，不知道要用哪個 schema 驗`]);

  for (const ep of c.endpoints) {
    if (ep.response !== null && !(ep.response in c.schemas))
      fail(`${ep.method} ${ep.path}`, [`回應 schema ${ep.response} 不在 schemas 裡`]);
    if (ep.request !== undefined && ep.request !== "multipart" && !Object.hasOwn(c.schemas, ep.request))
      fail(`${ep.method} ${ep.path}`, [`請求 schema ${ep.request} 不在 schemas 裡（JSON body 填 schema 名，上傳填 "multipart"）`]);
    for (const f of ep.fixtures) {
      const spec = c.fixtures[f];
      if (spec !== ep.response)
        fail(`${c.name}/${f}`, [`是 ${ep.method} ${ep.path} 的範例，manifest 卻寫 ${JSON.stringify(spec)}`]);
    }
  }

  for (const [f, spec] of Object.entries(c.fixtures)) {
    const label = `${c.name}/${f}`;
    const isInvalid = f.startsWith("invalid/");
    const schemaName = typeof spec === "string" ? spec : spec.schema;
    const schema = c.schemas[schemaName];
    if (!schema) {
      fail(label, [`schema ${schemaName} 不在 schemas 裡`]);
      continue;
    }
    if (isInvalid !== (typeof spec !== "string")) {
      fail(label, ["invalid/ 底下的檔要寫 {schema, expect}，其他檔只寫 schema 名"]);
      continue;
    }
    const path = join(dir, f);
    if (!onDisk.has(f)) {
      fail(label, ["manifest 有列，檔案不存在"]);
      continue;
    }
    let data: unknown;
    try {
      data = readJson(path);
    } catch (e) {
      fail(label, [`不是合法 JSON：${(e as Error).message}`]);
      continue;
    }
    const r = parse(schema, data);
    if (typeof spec === "string") {
      if (r.success) {
        passes++;
        console.log(`PASS     ${label} (${schemaName})`);
      } else fail(`${label} (${schemaName})`, formatIssues(r.error));
      continue;
    }
    if (r.success) {
      fail(`${label} (${schemaName})`, ["壞檔應該被擋，卻通過了"]);
      continue;
    }
    const reasons = formatIssues(r.error);
    if (!reasons.some((x) => x.includes(spec.expect))) {
      fail(`${label} (${schemaName})`, [`擋下的原因不對：要含「${spec.expect}」，實際是：`, ...reasons]);
      continue;
    }
    blocked++;
    console.log(`BLOCKED  ${label} (${schemaName})`);
    for (const x of reasons) console.log(`         ${x}`);
  }

  const out = schemaFilePath(c);
  const want = buildSchemaFile(c);
  const rel = relative(ROOT, out);
  if (!existsSync(out)) fail(rel, ["還沒匯出：跑 npm run export 並提交"]);
  else if (readFileSync(out, "utf8") !== want) fail(rel, ["和 src 不一致：跑 npm run export 並提交"]);
}

const concepts = await loadConcepts();
for (const x of schemaIndex(concepts).conflicts) fail("schema 名", [x]);
for (const c of concepts) checkConcept(c);
{
  const rel = relative(ROOT, MANIFEST_PATH);
  if (!existsSync(MANIFEST_PATH)) fail(rel, ["還沒匯出：跑 npm run export 並提交"]);
  else if (readFileSync(MANIFEST_PATH, "utf8") !== buildManifest(concepts)) fail(rel, ["和 src 不一致：跑 npm run export 並提交"]);
}
for (const d of listJson(FIXTURES)) {
  const top = d.split("/")[0];
  if (d.split("/").length < 2 || !concepts.some((c) => c.name === top))
    fail(`fixtures/${d}`, ["不屬於任何概念（src/<概念>.ts）"]);
}
console.log(`\ncheck: ${passes} PASS, ${blocked} BLOCKED, ${fails} FAIL（概念：${concepts.map((c) => c.name).join("、")}）`);
process.exit(fails === 0 ? 0 : 1);
