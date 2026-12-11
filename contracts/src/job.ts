/**
 * 上傳後的工作（job）：狀態（JobStatus）與進度事件（ProgressEvent）。
 * JobStatus 由 D1e 從 D1d 的 StageRecord 轉出；ProgressEvent 和 D1d 總管發的事件同一組欄位，D1e 原樣落檔。
 */
import { z } from "zod";
import {
  type Endpoint,
  type FixtureManifest,
  Count,
  DateTime,
  ErrorBody,
  ErrorResponse,
  Id,
  Ms,
} from "./common.ts";

export const Progress = z
  .strictObject({ current: Count, total: Count })
  .refine((p) => p.current <= p.total, { path: ["current"], message: "current 不能大於 total" });

export const CallKind = z.enum(["tool", "resource", "prompt"]);

/** 一次 MCP 呼叫；name 是掛載後的名字。stub＝這次回的是合約範例資料（服務還沒做好）。 */
export const ToolCall = z.strictObject({ kind: CallKind, name: Id, ms: Ms, ok: z.boolean(), stub: z.boolean() });

/**
 * 一站。id 不寫死，建議值：upload、ingest、pose、count、standards、judge、coach、verify、persist。
 * 總管回的 timeout 由 D1e 轉成 failed＋error.code＝timeout。
 */
export const Stage = z
  .strictObject({
    id: Id,
    name: z.strictObject({ en: Id, zh: Id.optional() }),
    state: z.enum(["pending", "running", "done", "failed", "skipped"]),
    started_at: DateTime.nullable(),
    ms: Ms.nullable(),
    progress: Progress.nullable(),
    mcp_tool: Id.nullable(),
    tool_calls: z.array(ToolCall),
    error: ErrorBody.nullable(),
  })
  .superRefine((s, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    const finished = s.state === "done" || s.state === "failed";
    if (finished && s.ms === null) issue("ms", `state 是 ${s.state} 時要有 ms`);
    if ((s.state === "pending" || s.state === "running") && s.ms !== null)
      issue("ms", "還沒跑完（pending／running）時 ms 填 null");
    if ((s.state === "pending") !== (s.started_at === null) && s.state !== "skipped")
      issue("started_at", "pending 時 started_at 填 null，開始跑之後要有值");
    if ((s.state === "failed") !== (s.error !== null)) issue("error", "state 是 failed 時才有 error，其他時候填 null");
  });

export const JobState = z.enum(["queued", "running", "done", "failed"]);

/**
 * 工作結束時各站怎麼記（PM 代 Boss 12/11 定）：
 * - done＝必要站都沒失敗（D1d：只有 required 的站 failed／timeout 才讓 job 變 failed）。
 *   這時不能有 running 或 pending 的站：完成的記 done、跳過的記 skipped、失敗的非必要站記 failed（帶 error）。
 * - failed＝有必要站失敗；不能還有 running 的站。
 * Stage 沒有 required 欄，「失敗的站是不是必要站」由後端負責，合約只擋還沒跑完的站。
 */
export const JobStatus = z
  .strictObject({
    job_id: Id,
    state: JobState,
    created_at: DateTime,
    total_ms: Ms.nullable(),
    session_id: Id.nullable(),
    error: ErrorBody.nullable(),
    stages: z.array(Stage),
  })
  .superRefine((j, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    const finished = j.state === "done" || j.state === "failed";
    if (finished !== (j.total_ms !== null)) issue("total_ms", "工作結束（done／failed）才有 total_ms，其他時候填 null");
    if (j.state === "done" && j.session_id === null) issue("session_id", "done 時要有 session_id");
    if ((j.state === "failed") !== (j.error !== null)) issue("error", "state 是 failed 時才有 error，其他時候填 null");
    if (j.state === "queued" && j.stages.some((s) => s.state !== "pending"))
      issue("stages", "queued 時每一站都要是 pending");
    if (j.state === "done")
      j.stages.forEach((s, i) => {
        if (s.state === "running" || s.state === "pending")
          ctx.addIssue({ code: "custom", path: ["stages", i, "state"], message: "done 時不能有 running 或 pending 的站" });
      });
    if (j.state === "failed" && j.stages.some((s) => s.state === "running"))
      issue("stages", "failed 時不能還有 running 的站");
  });

/**
 * 進度事件：run log 的一行，也是事件端點回的一則。不放參數值、不放影像。
 * API 自己發兩則：上傳完成（step_id＝upload、phase＝end）、工作結束（step_id＝done、phase＝end，state＝整個工作的結果）。
 * kind、name、ok、stub 只有 mcp_call 有值，其他 phase 填 null（不省略 key）。
 * stub（ROY-727）：這次 MCP 回應的 meta 標了 stub＝true（D1c 假站回的是合約範例）；沒標＝false。
 * D1d 從回應 meta 帶進來，D1e 照它填 JobStatus 的 tool_calls[].stub。
 */
export const ProgressEvent = z
  .strictObject({
    seq: z.int().min(1),
    ts: DateTime,
    job_id: Id,
    step_id: Id,
    step_name: Id,
    phase: z.enum(["start", "progress", "end", "mcp_call"]),
    state: z.enum(["running", "done", "failed", "timeout", "skipped"]),
    ms: Ms.nullable(),
    progress: Progress.nullable(),
    error: ErrorBody.nullable(),
    kind: CallKind.nullable(),
    name: Id.nullable(),
    ok: z.boolean().nullable(),
    stub: z.boolean().nullable(),
  })
  .superRefine((e, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: "custom", path: [path], message });
    const timed = e.phase === "end" || e.phase === "mcp_call";
    if (timed !== (e.ms !== null)) issue("ms", "只有 end 與 mcp_call 有 ms，其他 phase 填 null");
    if ((e.phase === "start" || e.phase === "progress") && e.state !== "running")
      issue("state", `phase 是 ${e.phase} 時 state 要是 running`);
    if (e.phase === "end" && e.state === "running") issue("state", "phase 是 end 時 state 不能是 running");
    if (e.phase === "progress" && e.progress === null) issue("progress", "phase 是 progress 時要有 progress");
    const isCall = e.phase === "mcp_call";
    for (const k of ["kind", "name", "ok", "stub"] as const)
      if (isCall !== (e[k] !== null)) issue(k, `只有 mcp_call 有 ${k}，其他 phase 填 null`);
    if (isCall && e.ok !== null && e.state !== (e.ok ? "done" : "failed"))
      issue("state", "mcp_call 成功時 state 是 done，失敗時是 failed");
    const bad = e.state === "failed" || e.state === "timeout";
    if (bad !== (e.error !== null)) issue("error", "state 是 failed／timeout 時才有 error，其他時候填 null");
  });

/** GET /api/jobs/{job_id}/events?after=<seq> 的回應：seq 大於 after 的事件，seq 連續、同一個 job。 */
export const ProgressEventList = z.array(ProgressEvent).superRefine((list, ctx) => {
  list.forEach((e, i) => {
    const prev = list[i - 1];
    if (!prev) return;
    if (e.seq !== prev.seq + 1)
      ctx.addIssue({ code: "custom", path: [i, "seq"], message: `seq 要連續：前一則是 ${prev.seq}，這則是 ${e.seq}` });
    if (e.job_id !== prev.job_id)
      ctx.addIssue({ code: "custom", path: [i, "job_id"], message: "同一份清單的事件要屬於同一個 job" });
  });
});

/** POST /api/jobs 的 multipart 欄位（請求，不是回應；寫在這裡給前端與 D1e 對照）。 */
export const UPLOAD_FIELDS = {
  video: "檔案，必填",
  exercise: "必填",
  user_id: "必填，格式見 C1c 的 UserProfile",
  lang: "en｜zh，選填；沒給用後端預設",
  consent_cloud: "布林，選填；沒給記 false",
  compare: "布林，選填，預設 false；true 時加跑期中簡單教練當 System 1 對照",
} as const;

/** POST /api/jobs → 202。 */
export const JobCreated = z.strictObject({ job_id: Id });

export const schemas = { JobStatus, ProgressEvent, ProgressEventList, JobCreated, ErrorResponse };

export const contractNames = { job_status: "JobStatus", event: "ProgressEvent" };

export const endpoints: Endpoint[] = [
  {
    method: "POST",
    path: "/api/jobs",
    status: 202,
    response: "JobCreated",
    fixtures: ["created.json"],
    request: "multipart",
    note: "multipart；欄位見 UPLOAD_FIELDS",
  },
  {
    method: "GET",
    path: "/api/jobs/{job_id}",
    status: 200,
    response: "JobStatus",
    fixtures: ["queued.json", "running_judge.json", "done.json", "done_optional_failed.json", "failed.json"],
  },
  {
    method: "GET",
    path: "/api/jobs/{job_id}/events",
    status: 200,
    response: "ProgressEventList",
    fixtures: ["events.json"],
    note: "?after=<seq>，預設 0；回 seq 大於 after 的事件",
  },
];

export const fixtures: FixtureManifest = {
  "created.json": "JobCreated",
  "queued.json": "JobStatus",
  "running_judge.json": "JobStatus",
  "done.json": "JobStatus",
  "done_optional_failed.json": "JobStatus",
  "failed.json": "JobStatus",
  "events.json": "ProgressEventList",
  "error_not_found.json": "ErrorResponse",
  "invalid/stage_state_timeout.json": { schema: "JobStatus", expect: "$.stages[2].state: Invalid option" },
  "invalid/done_without_session_id.json": { schema: "JobStatus", expect: "done 時要有 session_id" },
  "invalid/events_seq_gap.json": { schema: "ProgressEventList", expect: "seq 要連續" },
  "invalid/mcp_call_without_name.json": { schema: "ProgressEventList", expect: "只有 mcp_call 有 name" },
  "invalid/mcp_call_stub_null.json": { schema: "ProgressEventList", expect: "$[5].stub: 只有 mcp_call 有 stub，其他 phase 填 null" },
  "invalid/done_with_running_stage.json": { schema: "JobStatus", expect: "$.stages[3].state: done 時不能有 running 或 pending 的站" },
  "invalid/done_with_pending_stage.json": { schema: "JobStatus", expect: "$.stages[8].state: done 時不能有 running 或 pending 的站" },
  "invalid/progress_event_without_progress.json": { schema: "ProgressEventList", expect: "phase 是 progress 時要有 progress" },
  "invalid/event_with_args.json": { schema: "ProgressEventList", expect: 'Unrecognized key: "args"' },
};
