// Worker 的 /api/* 交給合約 mock：回的 JSON 和範例檔一樣，每個概念的端點都掛上。
import { describe, expect, it } from "vitest";
import health from "../../../contracts/fixtures/health/ok.json";
import worker from "./index";

const call = (path: string, init?: RequestInit) =>
  worker.fetch(new Request(`http://localhost${path}`, init) as Parameters<typeof worker.fetch>[0]);

describe("worker /api/* → mockFetch", () => {
  it("/api/health 回 contracts/fixtures/health/ok.json", async () => {
    const res = await call("/api/health");
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual(health);
  });

  it("每個概念都掛上了：動作目錄、紀錄、上限、工作都有回應", async () => {
    for (const path of ["/api/exercises", "/api/users/demo_novice/sessions", "/api/limits", "/api/jobs/x?scenario=done"])
      expect((await call(path)).status, path).toBe(200);
    expect((await call("/api/nope")).status).toBe(404);
  });

  it("?scenario= 選範例：done_optional_failed 是 verify 站失敗、job 仍是 done", async () => {
    type Job = { state: string; stages: { id: string; state: string }[] };
    const job = (await (await call("/api/jobs/x?scenario=done_optional_failed")).json()) as Job;
    expect(job.state).toBe("done");
    expect(job.stages.find((s) => s.id === "verify")?.state).toBe("failed");
  });

  it("不是 /api/ 的路徑回 404（網頁由 assets 處理）", async () => {
    expect((await call("/")).status).toBe(404);
  });
});
