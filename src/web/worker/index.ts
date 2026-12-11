/**
 * 前端的 Worker：/api/* 一律交給合約的 mock（contracts/mock/handler.ts 的 mockFetch），其他路徑回 404（網頁由 assets 處理）。
 * 真資料不經過這裡：前端直接打 Pi 的入口（contracts/api.md）。
 * Worker 沒有檔案系統：概念模組、範例檔、測試影片在打包時由 Vite 的 import.meta.glob 放進來。
 */
import { type ConceptModule, type MockHost, mockFetch } from "../../../contracts/mock/handler.ts";

const SRC = "../../../contracts/src/";
const FIXTURES = "../../../contracts/fixtures/";
const ASSETS = "../../../contracts/mock/assets/";

const sources = import.meta.glob<ConceptModule>("../../../contracts/src/*.ts", { eager: true });
const fixtures = import.meta.glob<unknown>("../../../contracts/fixtures/**/*.json", { eager: true, import: "default" });
// 測試影片不進 repo（npm --prefix contracts run mock:assets 產生）；沒產生就沒有，取影片的端點回 404。
const assets = import.meta.glob<string>("../../../contracts/mock/assets/*", { eager: true, query: "?inline", import: "default" });

/** 跟 Node 的 loadConcepts 同一個規則：src/ 底下有匯出 schemas 的檔才算概念，名字是檔名。 */
const modules: MockHost["modules"] = Object.fromEntries(
  Object.entries(sources)
    .filter(([, mod]) => "schemas" in mod)
    .map(([path, mod]) => [path.slice(SRC.length).replace(/\.ts$/, ""), mod]),
);

const host: MockHost = {
  modules,
  // 打包進來的 JSON 是同一個物件，每次給一份新的，免得某個請求改到下一個請求看到的範例。
  loadFixture: (concept, file) => {
    const data = fixtures[`${FIXTURES}${concept}/${file}`];
    if (data === undefined) throw new Error(`no fixture ${concept}/${file}`);
    return structuredClone(data);
  },
  loadAsset: (name) => {
    const dataUrl = assets[`${ASSETS}${name}`];
    if (!dataUrl) return null;
    return Uint8Array.from(atob(dataUrl.slice(dataUrl.indexOf(",") + 1)), (c) => c.charCodeAt(0));
  },
};

export default {
  fetch(request) {
    const url = new URL(request.url);
    // 即時端點（C1f）不在合約的 mock 裡：要靠 live_id 串起來，還有 WebSocket
    if (url.pathname.startsWith("/api/live/")) return import("./live-mock").then((m) => m.liveMock(request));
    if (url.pathname.startsWith("/api/")) return mockFetch(request, host);
    return new Response(null, { status: 404 });
  },
} satisfies ExportedHandler<Env>;
