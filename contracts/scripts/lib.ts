/**
 * check／export／validate 共用：掃描 src/ 的概念、產生 JSON Schema、把 Zod 錯誤印成「路徑：原因」。
 * 只給 Node 腳本用；前端 import 的是 src/，不會碰到這個檔。
 */
import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { z } from "zod";
import type { Endpoint, FixtureManifest } from "../src/common.ts";

export const ROOT = resolve(import.meta.dirname, "..");
export const SRC = join(ROOT, "src");
export const FIXTURES = join(ROOT, "fixtures");
export const SCHEMA_DIR = join(ROOT, "schema");

export type Concept = {
  name: string;
  /** 來源檔（src/ 底下的檔名）。 */
  file: string;
  schemas: Record<string, z.ZodType>;
  contractNames: Record<string, string>;
  endpoints: Endpoint[];
  fixtures: FixtureManifest;
};

/**
 * src/<概念>.ts 裡有匯出 `schemas` 的才算概念（common.ts 不算）。加概念只要加檔。
 * 概念名預設是檔名；模組匯出 `concept` 時用它（例：judge.ts 的匯出檔與範例目錄叫 judge_result）。
 */
export async function loadConcepts(): Promise<Concept[]> {
  const files = readdirSync(SRC)
    .filter((f) => f.endsWith(".ts"))
    .sort();
  const out: Concept[] = [];
  for (const f of files) {
    const mod = await import(pathToFileURL(join(SRC, f)).href);
    if (!mod.schemas) continue;
    out.push({
      name: mod.concept ?? f.replace(/\.ts$/, ""),
      file: f,
      schemas: mod.schemas,
      contractNames: mod.contractNames ?? {},
      endpoints: mod.endpoints ?? [],
      fixtures: mod.fixtures ?? {},
    });
  }
  return out;
}

/**
 * validate 用的名字表：schema 名與 `--schema` 名 → Zod。跨概念撞名列在 conflicts（check 會報 FAIL）。
 */
export function schemaIndex(concepts: Concept[]): { index: Map<string, z.ZodType>; conflicts: string[] } {
  const index = new Map<string, z.ZodType>();
  const owner = new Map<string, string>();
  const conflicts: string[] = [];
  for (const c of concepts) {
    const names: [string, z.ZodType | undefined][] = [
      ...Object.entries(c.schemas),
      ...Object.entries(c.contractNames).map(([a, n]) => [a, c.schemas[n]] as [string, z.ZodType | undefined]),
    ];
    for (const [n, s] of names) {
      if (!s) continue;
      if (index.has(n) && index.get(n) !== s) conflicts.push(`「${n}」同時出現在 ${owner.get(n)} 和 ${c.name}`);
      index.set(n, s);
      owner.set(n, c.name);
    }
  }
  return { index, conflicts };
}

/**
 * 一個概念匯出成一個檔：所有 schema 放在 `$defs`；只有一個主 schema（contractNames 只有一個）時，
 * 檔案頂層再 `$ref` 到它，讓檔案本身就能拿來驗。
 * 注意：Zod 的 refine（跨欄位規則）匯不出去，JSON Schema 只驗形狀；跨欄位規則用 `npm run validate`。
 */
export function buildSchemaFile(c: Concept): string {
  const defs: Record<string, unknown> = {};
  const hoist = (name: string, def: unknown) => {
    if (name in defs && JSON.stringify(defs[name]) !== JSON.stringify(def))
      throw new Error(`${c.name}: $defs.${name} 有兩種不同的定義`);
    defs[name] = def;
  };
  for (const [name, schema] of Object.entries(c.schemas)) {
    const js = z.toJSONSchema(schema, { target: "draft-2020-12", unrepresentable: "throw" }) as Record<
      string,
      unknown
    >;
    // 用 .meta({id}) 標過的子定義（例：rep_row、keyframe）Zod 會放在 $defs、用 $ref 指過去；搬到檔案頂層的 $defs。
    for (const [k, v] of Object.entries((js.$defs ?? {}) as Record<string, unknown>)) hoist(k, v);
    delete js.$defs;
    delete js.$schema;
    if (Object.keys(js).length === 1 && js.$ref === `#/$defs/${name}`) continue; // 本身就是被抽出來的子定義
    hoist(name, js);
  }
  const mains = Object.values(c.contractNames);
  const doc: Record<string, unknown> = {
    $schema: "https://json-schema.org/draft/2020-12/schema",
    $id: `${c.name}.schema.json`,
    $comment: "由 contracts/src 產生，不要手改；改 src 後跑 npm --prefix contracts run export",
  };
  if (mains.length === 1) doc.$ref = `#/$defs/${mains[0]}`;
  doc.$defs = defs;
  return `${JSON.stringify(doc, null, 2)}\n`;
}

export function schemaFilePath(c: Concept): string {
  return join(SCHEMA_DIR, `${c.name}.schema.json`);
}

/** Zod 路徑 → `$.reps[0].min_elbow`。 */
export function formatPath(path: readonly PropertyKey[]): string {
  return `$${path.map((p) => (typeof p === "number" ? `[${p}]` : `.${String(p)}`)).join("")}`;
}

/** 每個問題一行「路徑：原因」；缺鍵另外講清楚。 */
export function formatIssues(err: z.ZodError): string[] {
  return err.issues.map((i) => {
    const missing = i.code === "invalid_type" && "input" in i && i.input === undefined;
    return `${formatPath(i.path)}: ${missing ? `缺少必填鍵（${i.message}）` : i.message}`;
  });
}

export function parse(schema: z.ZodType, data: unknown) {
  return schema.safeParse(data, { reportInput: true });
}

export function readJson(path: string): unknown {
  return JSON.parse(readFileSync(path, "utf8"));
}

/** 列出 dir 底下所有 .json（相對 dir，含子目錄，排序）。 */
export function listJson(dir: string): string[] {
  let entries: string[];
  try {
    entries = readdirSync(dir, { recursive: true, encoding: "utf8" });
  } catch {
    return [];
  }
  return entries
    .filter((f) => f.endsWith(".json"))
    .map((f) => f.split("\\").join("/"))
    .sort();
}
