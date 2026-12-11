/**
 * npm run mock：本機 mock server（預設 http://127.0.0.1:8787）。回應全由 mock/handler.ts 的 mockFetch 產生。
 *   --port <埠>（預設 8787）  --host <位址>（預設 127.0.0.1，只聽本機）
 * 測試影片 mock/assets/pattern.mp4 不進 repo：不存在時先用 ffmpeg 產生（mock/make_assets.ts），沒有 ffmpeg 就跳過，
 * 取影片的端點回 404。
 */
import { existsSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { join } from "node:path";
import { Readable } from "node:stream";
import { parseArgs } from "node:util";
import { FIXTURES, loadConcepts, readJson, ROOT } from "../scripts/lib.ts";
import { type ConceptModule, mockFetch } from "./handler.ts";
import { ASSETS, makeAssets } from "./make_assets.ts";

const { values } = parseArgs({ options: { port: { type: "string", default: "8787" }, host: { type: "string", default: "127.0.0.1" } } });

if (!existsSync(join(ASSETS, "pattern.mp4"))) makeAssets();

const modules: Record<string, ConceptModule> = Object.fromEntries((await loadConcepts()).map((c) => [c.name, c]));
const host = {
  modules,
  loadFixture: (concept: string, file: string) => readJson(join(FIXTURES, concept, file)),
  loadAsset: (name: string) => {
    const p = join(ASSETS, name);
    return existsSync(p) ? new Uint8Array(readFileSync(p)) : null;
  },
};

const server = createServer(async (req, res) => {
  try {
    const headers = new Headers();
    for (const [k, v] of Object.entries(req.headers)) if (v !== undefined) headers.set(k, Array.isArray(v) ? v.join(", ") : v);
    const hasBody = req.method !== "GET" && req.method !== "HEAD";
    const request = new Request(`http://${req.headers.host ?? "localhost"}${req.url}`, {
      method: req.method,
      headers,
      body: hasBody ? (Readable.toWeb(req) as ReadableStream) : undefined,
      duplex: "half", // Node 的 fetch 收串流 body 要 duplex
    } as RequestInit);
    const response = await mockFetch(request, host);
    res.writeHead(response.status, Object.fromEntries(response.headers));
    res.end(Buffer.from(await response.arrayBuffer()));
    console.log(`${response.status} ${req.method} ${req.url}`);
  } catch (e) {
    console.error(e);
    res.writeHead(500, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { code: "internal", message: String(e).split("\n")[0] } }));
  }
});

server.listen(Number(values.port), values.host, () => {
  const n = Object.values(modules).reduce((k, m) => k + (m.endpoints?.length ?? 0), 0);
  console.log(`mock: http://${values.host}:${values.port}（${n} 個端點；fixtures 在 ${join(ROOT, "fixtures")}）`);
});
