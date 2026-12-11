#!/usr/bin/env node
// MCP 命名表檢查（零相依，Node 22 以上）。
//   node contracts/mcp/check.mjs              檢查 contracts/mcp/*.json，並比對 README 的命名表
//   node contracts/mcp/check.mjs <資料夾>      檢查別的資料夾（例：contracts/mcp/invalid/）
//   node contracts/mcp/check.mjs --markdown   印 README 用的命名表（貼進 README 的標記之間）
//   --strict                                  範例檔或 returns 的 schema 還不存在也算錯（C1、C1c 都合併後再開）
// 結束碼：0 全過；1 有檔被擋；2 用法錯誤。
// 名字規則照 fastmcp 4.0.3 原始碼（行號見 README「命名規則」）。

import { existsSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = realpathSync(dirname(fileURLToPath(import.meta.url)));
const ROOT = resolve(HERE, "..", "..");
const SCHEMA_DIR = join(ROOT, "contracts", "schema");
const BEGIN = "<!-- names:begin -->";
const END = "<!-- names:end -->";

const IDENT = /^[a-z][a-z0-9_]*$/;
const TICKET = /^(ROY-\d+|[A-Z]\d+[a-z0-9]*)$/; // Linear 票號；還沒開票時用草稿代號（例 D6b4）
const RETURNS = /^[a-z][a-z0-9_]*(\[\])?$/;
const EXAMPLE = /^contracts\/fixtures\/[a-z0-9_-]+\/([a-z0-9_-]+\.json)?(#\/[A-Za-z0-9_~/-]*)?$/;
const PARAM_TYPES = new Set(["string", "integer", "number", "boolean", "object", "array"]);
const WRITE_KEYS = ["user_id", "session_id"];
const USER_ID_PATTERN = "^[a-z0-9_-]{3,64}$"; // C1c UserProfile 的 user_id 格式
const JS_TYPE = { string: "string", integer: "number", number: "number", boolean: "boolean" };

const SPEC = {
  top: { req: ["namespace", "description", "tools", "resources", "prompts"], opt: ["$comment"] },
  // read_only 另外檢查，訊息要講清楚
  tool: {
    req: ["local_name", "mounted_name", "description", "params", "returns", "example",
      "owner_ticket", "verified", "deferred"],
    opt: ["read_only", "audit", "verified_evidence", "$comment"],
  },
  resource: {
    req: ["local_uri", "mounted_uri", "template", "description", "returns", "example",
      "owner_ticket", "verified", "deferred"],
    opt: ["verified_evidence", "$comment"],
  },
  prompt: {
    req: ["local_name", "mounted_name", "description", "params", "owner_ticket", "verified",
      "deferred"],
    opt: ["verified_evidence", "$comment"],
  },
  param: { req: ["name", "type", "required", "description"], opt: ["items", "default", "pattern"] },
};

// fastmcp 4.0.3 server/transforms/namespace.py:60-62（tool、prompt 名）、:25,74-80（URI）
const mountName = (ns, name) => `${ns}_${name}`;
const mountUri = (ns, uri) => {
  const m = /^([^:]+:\/\/)(.*?)$/.exec(uri);
  return m ? `${m[1]}${ns}/${m[2]}` : uri;
};

const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const snake = (s) => s.replace(/([a-z0-9])([A-Z])/g, "$1_$2").toLowerCase();

function usage(msg, code = 2) {
  if (msg) console.error(`check: ${msg}`);
  console.error("用法：node contracts/mcp/check.mjs [資料夾] [--strict] [--markdown]");
  process.exit(code);
}

function parseArgs(argv) {
  const opts = { dir: HERE, strict: false, markdown: false };
  let gotDir = false;
  for (const a of argv) {
    if (a === "--strict") opts.strict = true;
    else if (a === "--markdown") opts.markdown = true;
    else if (a === "-h" || a === "--help") usage("", 0);
    else if (a.startsWith("-")) usage(`不認得的選項 ${a}`);
    else if (gotDir) usage("只能給一個資料夾");
    else {
      opts.dir = resolve(a);
      gotDir = true;
    }
  }
  if (!existsSync(opts.dir) || !statSync(opts.dir).isDirectory()) usage(`找不到資料夾 ${opts.dir}`);
  opts.dir = realpathSync(opts.dir); // 走 symlink 進來也認得出是 contracts/mcp
  return opts;
}

function keys(obj, spec, where, errs) {
  if (!isObj(obj)) {
    errs.push(`${where}：要是物件`);
    return false;
  }
  for (const k of spec.req) if (!(k in obj)) errs.push(`${where}：缺 ${k}`);
  for (const k of Object.keys(obj)) {
    if (!spec.req.includes(k) && !spec.opt.includes(k)) errs.push(`${where}：不認得的欄位 ${k}`);
  }
  return true;
}

function schemaNames() {
  if (!existsSync(SCHEMA_DIR)) return null;
  const names = new Set();
  for (const f of readdirSync(SCHEMA_DIR).filter((f) => f.endsWith(".schema.json"))) {
    names.add(f.replace(/\.schema\.json$/, ""));
    try {
      const s = JSON.parse(readFileSync(join(SCHEMA_DIR, f), "utf8"));
      if (typeof s.title === "string") names.add(snake(s.title));
      for (const k of Object.keys(s.$defs ?? {})) names.add(snake(k));
    } catch {
      // 匯出檔壞掉由 C1 的 check 負責
    }
  }
  return names;
}

function pointer(data, ptr) {
  let cur = data;
  for (const raw of ptr.split("/").slice(1)) {
    const k = raw.replaceAll("~1", "/").replaceAll("~0", "~");
    if (cur === null || typeof cur !== "object" || !(k in cur)) return undefined;
    cur = cur[k];
  }
  return cur;
}

function checkExample(example, where, errs, warns, ctx) {
  if (typeof example !== "string" || !EXAMPLE.test(example)) {
    errs.push(`${where}：example 要寫 contracts/fixtures/<概念>/ 或 contracts/fixtures/<概念>/<檔>.json[#/指標]`);
    return;
  }
  const [rel, ptr] = example.split("#");
  const abs = join(ROOT, rel);
  if (!existsSync(abs)) {
    (ctx.strict ? errs : warns).push(`${where}：範例 ${rel} 還不存在（C1／C1c 合併後補）`);
    return;
  }
  let file = rel;
  if (rel.endsWith("/")) {
    // 資料夾：取檔名排序第一份
    const first = readdirSync(abs).filter((f) => f.endsWith(".json")).sort()[0];
    if (!first) return errs.push(`${where}：${rel} 裡沒有 .json 範例檔`);
    file = `${rel}${first}`;
  }
  let data;
  try {
    data = JSON.parse(readFileSync(join(ROOT, file), "utf8"));
  } catch (e) {
    errs.push(`${where}：範例 ${file} 不是合法 JSON：${e.message}`);
    return;
  }
  if (ptr !== undefined && pointer(data, ptr) === undefined) errs.push(`${where}：範例 ${file}#${ptr} 的指標找不到值`);
}

function checkReturns(item, where, errs, warns, ctx) {
  const { returns, example } = item;
  if (returns === null) {
    warns.push(`${where}：returns 是 null（還沒有合約 schema，假站沒有範例可回）`);
    if (example !== null) errs.push(`${where}：returns 是 null 時 example 也要是 null`);
    return;
  }
  if (typeof returns !== "string" || !RETURNS.test(returns)) {
    errs.push(`${where}：returns 要是合約 schema 名（例 session、judge_result[]）或 null`);
  } else if (ctx.schemas && !ctx.schemas.has(returns.replace(/\[\]$/, ""))) {
    // schema 由 C1、C1c 分幾個 PR 陸續匯出，所以平常只警告
    (ctx.strict ? errs : warns).push(`${where}：returns ${returns} 在 contracts/schema/ 還找不到`);
  }
  checkExample(example, where, errs, warns, ctx);
}

function checkCommon(item, where, errs) {
  if (typeof item.description !== "string" || !item.description.trim()) errs.push(`${where}：description 不能空`);
  if (typeof item.owner_ticket !== "string" || !TICKET.test(item.owner_ticket)) {
    errs.push(`${where}：owner_ticket 要寫票號（例 ROY-606），還沒開票寫草稿代號（例 D6b4）`);
  }
  if (typeof item.deferred !== "boolean") errs.push(`${where}：deferred 要是 true 或 false`);
  if (typeof item.verified !== "boolean") errs.push(`${where}：verified 要是 true 或 false`);
  else if (item.verified && !/^https?:\/\//.test(item.verified_evidence ?? "")) {
    errs.push(`${where}：verified 是 true 要附 verified_evidence（D1a 實跑輸出的連結）`);
  }
}

function checkName(ns, item, where, errs) {
  const { local_name: local, mounted_name: mounted } = item;
  if (typeof local !== "string" || !IDENT.test(local)) errs.push(`${where}：local_name 只能用小寫英數與底線`);
  if (mounted === undefined) return; // 缺欄位已由 keys() 報過
  if (typeof mounted !== "string") return errs.push(`${where}：mounted_name 要是字串`);
  if (!mounted.startsWith(`${ns}_`)) return errs.push(`${where}：名字沒帶 namespace：${mounted} 要以 ${ns}_ 開頭`);
  if (typeof local !== "string") return;
  if (local.startsWith(`${ns}_`)) errs.push(`${where}：local_name 不要再帶 ${ns}_（掛載後會變 ${mountName(ns, local)}）`);
  else if (mounted !== mountName(ns, local)) errs.push(`${where}：mounted_name 應為 ${mountName(ns, local)}，寫的是 ${mounted}`);
}

function checkParams(params, where, errs, promptArgs) {
  if (!Array.isArray(params)) return errs.push(`${where}：params 要是陣列`);
  const seen = new Set();
  params.forEach((p, i) => {
    const w = `${where}.params[${i}]`;
    if (!keys(p, SPEC.param, w, errs)) return;
    if (!IDENT.test(p.name ?? "")) errs.push(`${w}：name 只能用小寫英數與底線`);
    if (seen.has(p.name)) errs.push(`${w}：參數 ${p.name} 重複`);
    seen.add(p.name);
    if (!PARAM_TYPES.has(p.type)) errs.push(`${w}：type 要是 ${[...PARAM_TYPES].join("｜")}`);
    if (promptArgs && p.type !== "string") errs.push(`${w}：prompt 的參數只能是 string（MCP 規定）`);
    if (typeof p.required !== "boolean") errs.push(`${w}：required 要是 true 或 false`);
    if (typeof p.description !== "string" || !p.description.trim()) errs.push(`${w}：description 不能空`);
    if (p.type === "array" && !PARAM_TYPES.has(p.items)) errs.push(`${w}：array 要寫 items 型別`);
    if ("items" in p && p.type !== "array") errs.push(`${w}：只有 array 能寫 items`);
    if ("pattern" in p) {
      if (typeof p.pattern !== "string" || p.type !== "string") errs.push(`${w}：pattern 只能寫在 string 參數上，而且要是字串`);
      else {
        try {
          new RegExp(p.pattern);
        } catch {
          errs.push(`${w}：pattern 不是合法的正規表示式`);
        }
      }
    }
    if (p.name === "user_id" && p.pattern !== USER_ID_PATTERN) errs.push(`${w}：user_id 要寫 pattern ${USER_ID_PATTERN}`);
    if ("default" in p) {
      const want = JS_TYPE[p.type];
      const ok = want ? typeof p.default === want && (p.type !== "integer" || Number.isInteger(p.default)) : true;
      if (!ok) errs.push(`${w}：default 的型別和 type ${p.type} 不合`);
    }
  });
}

function checkTool(ns, t, where, errs, warns, ctx) {
  if (!keys(t, SPEC.tool, where, errs)) return;
  checkName(ns, t, where, errs);
  checkParams(t.params, where, errs, false);
  checkCommon(t, where, errs);
  checkReturns(t, where, errs, warns, ctx);
  if (!("read_only" in t)) errs.push(`${where}：tool 沒標 read_only（只讀填 true、會寫檔填 false）`);
  else if (typeof t.read_only !== "boolean") errs.push(`${where}：read_only 要是 true 或 false`);
  else if (!t.read_only && Array.isArray(t.params)) {
    const ok = t.params.some((p) => isObj(p) && WRITE_KEYS.includes(p.name) && p.required === true);
    if (!ok) errs.push(`${where}：寫入工具沒有 user_id 或 session_id 參數（必填），寫入要指明寫給誰`);
  }
  if ("audit" in t && t.audit !== "redact_args") errs.push(`${where}：audit 只能是 redact_args`);
}

function checkResource(ns, r, where, errs, warns, ctx) {
  if (!keys(r, SPEC.resource, where, errs)) return;
  let ok = true;
  for (const k of ["local_uri", "mounted_uri"]) {
    const u = r[k];
    if (typeof u !== "string") {
      errs.push(`${where}：${k} 要是字串`);
      ok = false;
    } else if (!/^[a-z][a-z0-9+.-]*:\/\/./.test(u)) {
      errs.push(`${where}：resource 沒有 ://：${k} = ${u}（沒有 :// 的 URI，fastmcp 掛載時不加 namespace）`);
      ok = false;
    } else if (u.includes("{?")) {
      errs.push(`${where}：${k} 不要用 {?query} 模板（fastmcp 4.0.3 掛載後有已知問題）`);
    }
  }
  if (ok) {
    const want = mountUri(ns, r.local_uri);
    if (r.mounted_uri !== want) errs.push(`${where}：mounted_uri 應為 ${want}，寫的是 ${r.mounted_uri}`);
    const isTemplate = /\{[^}]+\}/.test(r.local_uri);
    if (r.template !== isTemplate) errs.push(`${where}：template 應為 ${isTemplate}`);
  }
  checkCommon(r, where, errs);
  checkReturns(r, where, errs, warns, ctx);
}

function checkPrompt(ns, p, where, errs) {
  if (!keys(p, SPEC.prompt, where, errs)) return;
  checkName(ns, p, where, errs);
  checkParams(p.params, where, errs, true);
  checkCommon(p, where, errs);
}

function checkFile(path, ctx) {
  const errs = [];
  const warns = [];
  let doc;
  try {
    doc = JSON.parse(readFileSync(path, "utf8"));
  } catch (e) {
    return { errs: [`不是合法 JSON：${e.message}`], warns, doc: null };
  }
  if (!keys(doc, SPEC.top, "檔案", errs)) return { errs, warns, doc: null };
  const ns = doc.namespace;
  if (typeof ns !== "string" || !IDENT.test(ns)) {
    errs.push("namespace 只能用小寫英數與底線，開頭是字母");
    return { errs, warns, doc: null };
  }
  if (basename(path) !== `${ns}.json`) errs.push(`檔名要是 ${ns}.json`);
  if (typeof doc.description !== "string" || !doc.description.trim()) errs.push("description 不能空");
  const lists = { tools: checkTool, resources: checkResource, prompts: checkPrompt };
  for (const [list, fn] of Object.entries(lists)) {
    if (!Array.isArray(doc[list])) {
      errs.push(`${list} 要是陣列`);
      doc[list] = [];
      continue;
    }
    doc[list].forEach((item, i) => {
      const label = isObj(item) ? (item.local_name ?? item.local_uri ?? "") : "";
      fn(ns, item, `${list}[${i}] ${label}`.trim(), errs, warns, ctx);
    });
  }
  if (!doc.tools.length && !doc.resources.length && !doc.prompts.length) errs.push("tools、resources、prompts 不能全空");
  return { errs, warns, doc };
}

function crossCheck(docs) {
  const errs = [];
  const seen = new Map();
  for (const { doc, rel } of docs) {
    for (const [list, key] of [["tools", "mounted_name"], ["resources", "mounted_uri"], ["prompts", "mounted_name"]]) {
      for (const item of doc[list]) {
        // 缺名字或不是物件的項目，單檔檢查已經擋了
        if (!isObj(item) || typeof item[key] !== "string") continue;
        // 模板只看結構：{id} 和 {user_id} 是同一個 URI
        const id = `${list}:${item[key].replace(/\{[^}]*\}/g, "{}")}`;
        if (seen.has(id)) errs.push(`${rel}：${item[key]} 和 ${seen.get(id)} 重複`);
        else seen.set(id, rel);
      }
    }
  }
  return errs;
}

function markdown(docs) {
  const yes = (b) => (b ? "是" : "否");
  const state = (x) => [x.verified ? "已實跑" : "未實跑", x.deferred ? "延後" : ""].filter(Boolean).join("、");
  const code = (s) => (s ? `\`${s}\`` : "—");
  const rows = [
    "| namespace | 種類 | 掛載後名稱 | 本地名 | 唯讀 | 回傳 | 負責票 | 狀態 |",
    "| --- | --- | --- | --- | --- | --- | --- | --- |",
  ];
  for (const { doc } of docs) {
    const ns = doc.namespace;
    for (const t of doc.tools) {
      rows.push(`| ${ns} | tool | ${code(t.mounted_name)} | ${code(t.local_name)} | ${yes(t.read_only)} | ${code(t.returns)} | ${t.owner_ticket} | ${state(t)} |`);
    }
    for (const r of doc.resources) {
      const kind = r.template ? "resource 模板" : "resource";
      rows.push(`| ${ns} | ${kind} | ${code(r.mounted_uri)} | ${code(r.local_uri)} | 是 | ${code(r.returns)} | ${r.owner_ticket} | ${state(r)} |`);
    }
    for (const p of doc.prompts) {
      rows.push(`| ${ns} | prompt | ${code(p.mounted_name)} | ${code(p.local_name)} | — | — | ${p.owner_ticket} | ${state(p)} |`);
    }
  }
  return `${BEGIN}\n${rows.join("\n")}\n${END}`;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const ctx = { strict: opts.strict, schemas: schemaNames() };
  const files = readdirSync(opts.dir).filter((f) => f.endsWith(".json")).sort();
  const relDir = relative(ROOT, opts.dir) || ".";
  if (!files.length) usage(`${relDir} 裡沒有 .json`);

  const docs = [];
  let blocked = 0;
  let nwarn = 0;
  if (!opts.markdown) console.log(`== MCP 命名表檢查：${relDir}（${files.length} 檔）`);
  for (const f of files) {
    const path = join(opts.dir, f);
    const rel = relative(ROOT, path);
    const { errs, warns, doc } = checkFile(path, ctx);
    if (doc) docs.push({ doc, rel, ok: !errs.length });
    if (opts.markdown) continue;
    if (errs.length) {
      blocked += 1;
      console.log(`BLOCKED  ${rel}`);
      for (const e of errs) console.log(`  - ${e}`);
    } else {
      console.log(`PASS     ${rel}（tool ${doc.tools.length}、resource ${doc.resources.length}、prompt ${doc.prompts.length}）`);
    }
    for (const w of warns) console.log(`  WARN ${w}`);
    nwarn += warns.length;
  }

  const cross = crossCheck(docs);
  if (opts.markdown) {
    if (docs.length !== files.length || docs.some((d) => !d.ok) || cross.length) {
      console.error("check: 有檔被擋，先跑一次不帶 --markdown 看原因");
      process.exit(1);
    }
    console.log(markdown(docs));
    return;
  }

  for (const e of cross) console.log(`BLOCKED  ${e}`);
  let readmeErr = 0;
  const readme = join(opts.dir, "README.md");
  if (opts.dir === HERE && existsSync(readme) && !blocked && !cross.length) {
    const text = readFileSync(readme, "utf8");
    const a = text.indexOf(BEGIN);
    const b = text.indexOf(END);
    if (a < 0 || b < a || text.slice(a, b + END.length) !== markdown(docs)) {
      readmeErr = 1;
      console.log("BLOCKED  contracts/mcp/README.md：命名表和 JSON 不一致；跑 --markdown 重產後貼回標記之間");
    }
  }
  if (ctx.schemas === null) console.log("SKIP     returns 交叉比對：contracts/schema/ 還沒有（C1 合併後自動啟用）");

  if (!blocked && !cross.length) {
    const all = docs.flatMap(({ doc }) => [
      ...doc.tools.map((t) => ["tool", t.mounted_name, t.read_only ? "唯讀" : "寫入", t.deferred]),
      ...doc.resources.map((r) => [r.template ? "template" : "resource", r.mounted_uri, "唯讀", r.deferred]),
      ...doc.prompts.map((p) => ["prompt", p.mounted_name, "", p.deferred]),
    ]);
    const count = (k) => all.filter((x) => x[0] === k).length;
    console.log(`== 掛載後名稱（tool ${count("tool")}、resource ${count("resource")}、template ${count("template")}、prompt ${count("prompt")}；deferred ${all.filter((x) => x[3]).length}）`);
    for (const [kind, name, ro, deferred] of all) {
      console.log(`${kind.padEnd(9)}${name}${ro ? `  [${ro}]` : ""}${deferred ? "  (deferred)" : ""}`);
    }
  }
  const fail = blocked + cross.length + readmeErr;
  console.log(fail ? `== 結果：FAIL（${files.length} 檔中 ${blocked} 檔被擋，跨檔 ${cross.length} 則，README ${readmeErr} 則）` : `== 結果：PASS（${files.length} 檔，警告 ${nwarn} 則）`);
  process.exit(fail ? 1 : 0);
}

main();
