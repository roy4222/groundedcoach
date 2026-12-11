#!/usr/bin/env bash
# D1f（ROY-633）整條路：合成影片 → 啟動 API → 上傳（202）→ 輪詢到 done → 報告過合約檢查
# → 步驟清單、毫秒、MCP 名稱、tool／resource 兩種呼叫、judge 進度、平行／依序的時間都對 → 關掉自己啟動的 API。
#
#   scripts/e2e_slice.sh                  最後一行 e2e: PASS（結束碼 0）
#   GC_ORCH_MODE=sequential scripts/e2e_slice.sh
#   scripts/e2e_slice.sh --require-real   多查這一場呼叫過的元件是不是都是真的；還有假的就列出來、結束碼 1
#                                          （D1f 完成時預期是紅的，D1i 轉綠）
#
# 環境變數（沒設用預設）：
#   GC_ORCH_MODE=parallel｜sequential（預設 parallel）
#   GC_MCP_STUB_DELAY_MS（預設 200）：假站回應前等的毫秒，用來比較 judge 一步平行與依序的時間；
#     judge 是真的 server、用假模型（GC_JUDGE_PROVIDER 沒設或 fake）而且沒設 GC_JUDGE_FAKE_SCRIPT 時，
#     假模型也等同樣的毫秒（腳本自己寫一份 {"delay_s": …}）
#   E2E_EXERCISE（預設 bicep_curl）、E2E_USER（預設 e2e_user）、E2E_TIMEOUT_S（預設 180）
#   E2E_OUT：設了就把 job、事件、報告、session、API log、稽核與呼叫紀錄複製到這個資料夾（證據用）
# 一律匯出 GC_API_OPEN=1、GC_API_RUNNER=orchestrator；GC_RUNS_DIR、GC_DATA_DIR 用這次的暫存資料夾。
# 只 kill 自己啟動的 API（記下的 PID）。不需要任何金鑰。
#
# 報告與 session 都用真的存檔層 groundedcoach.store（D5a）：報告落在這次的 GC_DATA_DIR。
#
# 姿勢（vision_analyze_set）還是 D1c 假站時：假站回合約的 session 範例、不寫檔，但真的 Form Judge
# 要讀 runs/sessions/<id>.json 與關鍵幀，所以腳本把範例 session 和佔位的關鍵幀放到真的 vision 會寫的
# 位置（只在 vision 是假站時做；--require-real 照樣把 vision 和這份放上去的 session 列成假的）。
# session server（D5a）是真的：休息（45）、Coach（50）用工作自己的 session_id 讀 session 檔，所以
# 拿到 202 之後馬上把同一份範例放到工作的 session_id（真的 vision 收到 session_id 就寫在那裡）。
# 假站先等 GC_MCP_STUB_DELAY_MS 才回，後面還有 judge，來得及；沒來得及時 Coach 那條檢查會紅
# （GC_MCP_STUB_DELAY_MS=0 時餘裕最小）。
# D2a4 之後這步自動不做。
#
# vision 是真的（D2a4）時：沒設 GC_POSE_BACKEND 而且建不起預設的姿勢後端（沒有模型檔，例 CI）就用假姿勢
# （GC_POSE_BACKEND=fake、GC_FAKE_REPS=6），真的 vision 照樣分析上傳的影片、寫 session 檔。
# 關鍵幀（D2a3）還沒合併時，API 起動前掛 tests/e2e/placeholder_keyframes.py 的佔位關鍵幀給 judge。
# --require-real 會把假姿勢（session.model.pose）和佔位關鍵幀都列成假的。
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"

REQUIRE_REAL=0
for arg in "$@"; do
  case "$arg" in
    --require-real) REQUIRE_REAL=1 ;;
    -h|--help) sed -n '2,35p' "$0"; exit 0 ;;
    *) echo "e2e: unknown argument: $arg" >&2; exit 2 ;;
  esac
done

export PATH="$HOME/.local/bin:$PATH"
if [[ -n "${GC_VERIFY_QUICK+x}" ]]; then
  UV_RUN=(uv run --no-sync)  # 從 scripts/verify 叫：它已經 uv sync 過（--quick 時刻意不 sync）
else
  UV_RUN=(uv run --frozen)
fi
PY="$("${UV_RUN[@]}" python -c 'import sys; print(sys.executable)')"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/gc_e2e.XXXXXX")"
API_PID=""
SHOW_API_LOG=1  # API 停掉之後的失敗是內容檢查，不印 API log
cleanup() {
  local rc=$?
  if [[ -n "$API_PID" ]] && kill -0 "$API_PID" 2>/dev/null; then
    kill "$API_PID" 2>/dev/null || true
    wait "$API_PID" 2>/dev/null || true
  fi
  if [[ $rc -ne 0 && $SHOW_API_LOG == 1 && -f "$WORK/api.log" ]]; then
    echo "---- API log（最後 30 行）----" >&2
    tail -n 30 "$WORK/api.log" >&2 || true
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

export GC_API_OPEN=1
export GC_API_RUNNER=orchestrator
export GC_ORCH_MODE="${GC_ORCH_MODE:-parallel}"
export GC_MCP_STUB_DELAY_MS="${GC_MCP_STUB_DELAY_MS:-200}"
export GC_RUNS_DIR="$WORK/runs"
export GC_DATA_DIR="$WORK/data"
export GC_API_LOG_LEVEL="${GC_API_LOG_LEVEL:-warning}"
export GC_API_PORT="$("$PY" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
EXERCISE="${E2E_EXERCISE:-bicep_curl}"
USER_ID="${E2E_USER:-e2e_user}"
TIMEOUT_S="${E2E_TIMEOUT_S:-180}"
BASE="http://127.0.0.1:$GC_API_PORT"
mkdir -p "$GC_RUNS_DIR" "$GC_DATA_DIR"

echo "e2e: commit=$(git rev-parse --short HEAD 2>/dev/null || echo unknown) host=$(hostname) mode=$GC_ORCH_MODE stub_delay_ms=$GC_MCP_STUB_DELAY_MS require_real=$REQUIRE_REAL"

# 1. 合成影片（彩色背景＋移動方塊，13 秒：假姿勢後端在裡面做 6 下）
"$PY" - "$WORK/synth.mp4" <<'PY'
import sys

import cv2
import numpy as np

path, fps, w, h = sys.argv[1], 30, 320, 240
out = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
assert out.isOpened(), "cannot open VideoWriter"
for i in range(13 * fps):
    frame = np.full((h, w, 3), (90, 140, 150), np.uint8)
    x = 10 + (i * 4) % (w - 60)
    cv2.rectangle(frame, (x, h // 2 - 25), (x + 50, h // 2 + 25), (30, 200, 230), -1)
    out.write(frame)
out.release()
PY
echo "e2e: synthetic video $(stat -c %s "$WORK/synth.mp4" 2>/dev/null || stat -f %z "$WORK/synth.mp4") bytes"

# 1b. vision 還是假站：把它回的範例 session 放到真的 vision 會寫的位置，給真的 judge 讀；
#     judge 用假模型時，假模型也等假站同樣的毫秒（平行／依序的時間比較才有意義）
"$PY" - "$WORK" <<'PY'
import json
import os
import sys
from pathlib import Path

from groundedcoach import contracts
from groundedcoach.mcp.main import build_main, list_components, run_sync
from groundedcoach.mcp.stubs import stubbed_names

work, runs = Path(sys.argv[1]), Path(os.environ["GC_RUNS_DIR"])
stubs = set(stubbed_names(run_sync(lambda: list_components(build_main()))))
if "vision_analyze_set" in stubs:
    session = contracts.load_example("contracts/fixtures/session/bicep_curl.json")
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 佔位的小 JPEG；假模型不解碼
    for k in session["keyframes"]:
        (runs / k["ref"]).parent.mkdir(parents=True, exist_ok=True)
        (runs / k["ref"]).write_bytes(jpeg)
    (runs / "sessions").mkdir(parents=True, exist_ok=True)
    (runs / "sessions" / f"{session['session_id']}.json").write_text(json.dumps(session), "utf-8")
    (work / "vision_stub_session.json").write_text(json.dumps(session), "utf-8")  # 3b 放到工作的 session_id
    print(
        f"e2e: vision is a stub: placed example session {session['session_id']} "
        f"+ {len(session['keyframes'])} placeholder keyframes under GC_RUNS_DIR for the real judge"
    )
else:
    # vision 是真的：建不起預設的姿勢後端（沒有模型檔）就用假姿勢；D2a3 還沒合併就掛佔位關鍵幀
    if not os.environ.get("GC_POSE_BACKEND") and not os.environ.get("GC_POSE_MODEL"):
        from groundedcoach.config import load_settings
        from groundedcoach.pipeline import make_pose_model

        try:
            make_pose_model(load_settings()).close()
        except Exception as e:  # noqa: BLE001  沒有模型檔、缺原生庫……都改用假姿勢
            (work / "pose_fake").write_text(f"{type(e).__name__}: {e}"[:200], "utf-8")
            print(f"e2e: no pose model ({type(e).__name__}): vision uses GC_POSE_BACKEND=fake, GC_FAKE_REPS=6")
    from tests.e2e import placeholder_keyframes

    if placeholder_keyframes.needed():
        (work / "placeholder_keyframes").write_text("1", "utf-8")
        print("e2e: keyframes (D2a3) not merged: the API mounts placeholder keyframes for the judge")
delay = int(os.environ.get("GC_MCP_STUB_DELAY_MS") or 0)
fake_judge = (os.environ.get("GC_JUDGE_PROVIDER") or "fake") == "fake"
if "judge_ask_rep" not in stubs and fake_judge and delay > 0 and not os.environ.get("GC_JUDGE_FAKE_SCRIPT"):
    (work / "judge_fake.json").write_text(json.dumps({"delay_s": delay / 1000}), "utf-8")
    print(f"e2e: judge is real with the fake model: fake model waits {delay} ms per call too")
PY
if [[ -f "$WORK/judge_fake.json" ]]; then
  export GC_JUDGE_FAKE_SCRIPT="$WORK/judge_fake.json"
  export E2E_JUDGE_FAKE_DELAY=1
fi
if [[ -f "$WORK/pose_fake" ]]; then
  export GC_POSE_BACKEND=fake GC_FAKE_REPS=6
fi
export E2E_PLACEHOLDER_KEYFRAMES=""
[[ -f "$WORK/placeholder_keyframes" ]] && E2E_PLACEHOLDER_KEYFRAMES=1

# 2. 啟動 API（只記自己的 PID）；D2a3 還沒合併時先掛佔位關鍵幀，再跑同一個 main
if [[ -n "$E2E_PLACEHOLDER_KEYFRAMES" ]]; then
  "$PY" -c 'import sys; from tests.e2e.placeholder_keyframes import install; install(); from groundedcoach.api.__main__ import main; sys.exit(main())' >"$WORK/api.log" 2>&1 &
else
  "$PY" -m groundedcoach.api >"$WORK/api.log" 2>&1 &
fi
API_PID=$!
for _ in $(seq 1 120); do
  if ! kill -0 "$API_PID" 2>/dev/null; then echo "e2e: FAIL API exited during startup" >&2; exit 1; fi
  if curl -fsS -o /dev/null "$BASE/api/health" 2>/dev/null; then break; fi
  sleep 0.5
done
curl -fsS -o /dev/null "$BASE/api/health" || { echo "e2e: FAIL API not healthy at $BASE" >&2; exit 1; }
echo "e2e: API pid=$API_PID at $BASE"

# 3. 上傳 → 202
code="$(curl -sS -o "$WORK/created.json" -w '%{http_code}' \
  -F "video=@$WORK/synth.mp4;type=video/mp4" -F "exercise=$EXERCISE" -F "user_id=$USER_ID" \
  "$BASE/api/jobs")"
[[ "$code" == "202" ]] || { echo "e2e: FAIL POST /api/jobs -> $code: $(cat "$WORK/created.json")" >&2; exit 1; }
# 3b. 拿 job_id；vision 還是假站時，同一份範例馬上放到工作的 session_id（真的 vision 寫的位置），
#     給 45、50 經 D5a 讀。工作已經在跑，所以和讀 job_id 同一個程序、只 import 標準庫（越快越好）；
#     session_id 照 D1e 的 session_id_for，工作結束後第 7 段核對放的檔名等於 job 的 session_id
export E2E_SESSION_PLACED=""
JOB_ID="$("$PY" - "$WORK/created.json" "$WORK/vision_stub_session.json" "$USER_ID" <<'PY'
import json
import os
import sys
from pathlib import Path

created, template, user_id = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
job_id = json.loads(created.read_text("utf-8"))["job_id"]
if template.is_file():
    sid = "s_" + job_id.removeprefix("job_")  # = groundedcoach.api.jobs.session_id_for
    session = {**json.loads(template.read_text("utf-8")), "session_id": sid, "user_id": user_id}
    (Path(os.environ["GC_RUNS_DIR"]) / "sessions" / f"{sid}.json").write_text(json.dumps(session), "utf-8")
    (created.parent / "placed_session_id").write_text(sid, "utf-8")
print(job_id)
PY
)"
echo "e2e: POST /api/jobs -> 202 job_id=$JOB_ID"
if [[ -f "$WORK/placed_session_id" ]]; then
  E2E_SESSION_PLACED="$(cat "$WORK/placed_session_id")"
  echo "e2e: vision is a stub: placed the example session as $E2E_SESSION_PLACED for rest (45) and Coach (50)"
fi

# 4. 輪詢到 done／failed
deadline=$((SECONDS + TIMEOUT_S))
state=""
while ((SECONDS < deadline)); do
  curl -fsS -o "$WORK/job.json" "$BASE/api/jobs/$JOB_ID"
  state="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["state"])' "$WORK/job.json")"
  [[ "$state" == "done" || "$state" == "failed" ]] && break
  sleep 0.2
done
echo "e2e: job state=$state"
curl -fsS -o "$WORK/events.json" "$BASE/api/jobs/$JOB_ID/events"
if [[ "$state" != "done" ]]; then
  echo "e2e: FAIL job did not finish as done: $(cat "$WORK/job.json")" >&2
  exit 1
fi
SESSION_ID="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["session_id"])' "$WORK/job.json")"
code="$(curl -sS -o "$WORK/report.json" -w '%{http_code}' "$BASE/api/sessions/$SESSION_ID/report")"
[[ "$code" == "200" ]] || { echo "e2e: FAIL GET report -> $code: $(cat "$WORK/report.json")" >&2; exit 1; }
session_code="$(curl -sS -o "$WORK/session.json" -w '%{http_code}' "$BASE/api/sessions/$SESSION_ID")"

# 5. 關掉自己啟動的 API（只 kill 記下的 PID）
kill "$API_PID"
wait "$API_PID" 2>/dev/null || true
API_PID=""
SHOW_API_LOG=0

if [[ -n "${E2E_OUT:-}" ]]; then
  mkdir -p "$E2E_OUT"
  cp "$WORK"/{job,events,report,session,created}.json "$WORK/api.log" "$E2E_OUT"/
  for f in mcp_audit.jsonl judge_calls.jsonl llm_calls.jsonl verification_log.csv; do
    cp "$GC_RUNS_DIR/$f" "$E2E_OUT"/ 2>/dev/null || true
  done
  echo "e2e: artifacts copied to $E2E_OUT"
fi

# 6. 報告過合約檢查
"$PY" scripts/contract_check.py --schema report "$WORK/report.json"

# 7. 步驟清單、MCP 呼叫、judge 進度、時間；--require-real 時查哪些還是假的
"$PY" - "$WORK" "$REQUIRE_REAL" "$session_code" "$USER_ID" <<'PY'
import json
import os
import sys
from pathlib import Path

from groundedcoach.mcp.main import build_main, list_components, run_sync
from groundedcoach.mcp.stubs import stubbed_names

work, require_real, session_code = Path(sys.argv[1]), sys.argv[2] == "1", sys.argv[3]
user_id = sys.argv[4]
runs = Path(os.environ["GC_RUNS_DIR"])
mode = os.environ["GC_ORCH_MODE"]
delay = int(os.environ.get("GC_MCP_STUB_DELAY_MS") or 0)
job = json.loads((work / "job.json").read_text())
events = json.loads((work / "events.json").read_text())
report = json.loads((work / "report.json").read_text())
fails: list[str] = []


def check(ok: bool, what: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {what}")
    if not ok:
        fails.append(what)


def jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# 驗收列的步驟（依序；中間可以有別張票的站，例 coach、verify）
EXPECTED = ["upload", "profile", "standards", "pose", "count", "judge", "report_fallback", "persist", "done"]
MCP_NAMES = {  # 這些步驟一定要經 MCP 呼叫到的名字（count、report_fallback 不呼叫 MCP）
    "profile": {"profile_get", "profile_get_policy"},
    "standards": {"gc://standards/rules/{exercise}", "gc://standards/questions/{exercise}"},
    "pose": {"vision_analyze_set"},
    "judge": {"judge_ask_rep"},
    "persist": {"session_save_report"},
}

# 步驟清單依序有 EXPECTED（事件裡 step_id 第一次出現的順序）
order = list(dict.fromkeys(e["step_id"] for e in events))
it = iter(order)
check(all(step in it for step in EXPECTED), f"steps in order: {' → '.join(order)}")
seqs = [e["seq"] for e in events]
check(seqs == list(range(1, len(events) + 1)), f"event seq 1..{len(events)} contiguous")

# 每步有毫秒數與呼叫的 MCP 名稱
stages = {s["id"]: s for s in job["stages"]}
end_ms = {e["step_id"]: e["ms"] for e in events if e["phase"] == "end"}
print(f"{'step':<16}{'state':<9}{'ms':>7}  mcp calls")
for step in EXPECTED:
    st = stages.get(step)
    ms = st["ms"] if st else end_ms.get(step)
    calls = st["tool_calls"] if st else []
    names = sorted({c["name"] for c in calls})
    state = st["state"] if st else ("done" if step in end_ms else "?")
    print(f"{step:<16}{state:<9}{ms if ms is not None else '-':>7}  {', '.join(names) or '—'} ({len(calls)})")
    if step == "report_fallback" and "coach" in stages:
        continue  # Coach 寫了報告：65 報告保底一定要是 skipped（下面查）；沒有 Coach 時跟其他步一樣要 done
    check(state == "done", f"{step}: done (state={state})")
    check(isinstance(ms, (int, float)), f"{step}: has ms")
    if step in MCP_NAMES:
        check(MCP_NAMES[step] <= set(names), f"{step}: called {sorted(MCP_NAMES[step])} via MCP")
        check(all(c["ok"] for c in calls), f"{step}: every MCP call ok")

# vision 是假站時腳本放的 session 檔，檔名要是這個工作的 session_id（D1e 的規則改了這裡會紅）
placed = os.environ.get("E2E_SESSION_PLACED")
if placed:
    check(placed == job["session_id"], f"placed session {placed} is this job's session_id {job['session_id']}")

# 存的報告是這個工作的：session_id、user_id 以送出工作的為準（站回的報告可能帶範例的 user_id）
check(
    report.get("session_id") == job["session_id"] and report.get("user_id") == user_id,
    f"saved report is this job's: session_id={report.get('session_id')} user_id={report.get('user_id')}",
)

# 其他票的站（50 Coach、60 Verifier）在時：報告是 Coach 寫、Verifier 查過的，65 報告保底跳過
others = [s["id"] for s in job["stages"] if s["id"] not in EXPECTED]
shown_others = ", ".join(f"{x}={stages[x]['state']}" for x in others) or "—"
print(f"info  other stations this run: {shown_others}")
meta = report.get("meta") or {}
if "coach" in stages:
    check(
        meta.get("source") == "coach" and stages["report_fallback"]["state"] == "skipped",
        f"report meta.source={meta.get('source')} (report_fallback {stages['report_fallback']['state']})",
    )
    verify_state = (stages.get("verify") or {}).get("state")
    check(
        meta.get("verified_by") == "verifier" and verify_state == "done",
        f"report verified_by={meta.get('verified_by')} (verify {verify_state})",
    )

# tool、resource（prompt 是 Coach 取的）都真的有呼叫（job 的 tool_calls，及主 server 稽核列）
kinds = {c["kind"] for s in job["stages"] for c in s["tool_calls"]}
check({"tool", "resource"} <= kinds, f"job tool_calls kinds: {sorted(kinds)}")
audit_file = runs / "mcp_audit.jsonl"
audit = [r for r in jsonl(audit_file) if r.get("job_id") == job["job_id"]]
n_calls = sum(len(s["tool_calls"]) for s in job["stages"])
if audit_file.is_file():
    check({"tool", "resource"} <= {r["kind"] for r in audit}, f"audit rows for this job: {len(audit)} (job tool_calls: {n_calls})")
    check(len(audit) == n_calls, "every MCP call in the job has an audit row on the main server")
else:
    print("SKIP  audit log not found (D1a audit middleware not installed)")

# 決策模型那一步有進度：第幾下／共幾下逐次增加
judge_calls = [c for c in stages["judge"]["tool_calls"] if c["name"] == "judge_ask_rep"]
n_reps = len(judge_calls)
progress = [e["progress"] for e in events if e["step_id"] == "judge" and e["phase"] == "progress"]
currents = [p["current"] for p in progress]
shown = ", ".join("{current}/{total}".format(**p) for p in progress)
check(n_reps > 0 and currents == list(range(1, n_reps + 1)) and all(p["total"] == n_reps for p in progress),
      f"judge progress {shown}")

# judge 每一題帶 maps_to_rule，Coach 對得到規則
check(
    not [e for e in report.get("errors") or [] if e.get("code") == "judge_unmapped"],
    "report has no judge_unmapped error (judge results carry maps_to_rule)",
)

# 平行／依序：假站（或假模型）延遲 × 下數
components = run_sync(lambda: list_components(build_main()))
stubs = set(stubbed_names(components))
judge_ms = stages["judge"]["ms"]
judge_delayed = "judge_ask_rep" in stubs or os.environ.get("E2E_JUDGE_FAKE_DELAY") == "1"
if delay > 0 and judge_delayed:
    bound = n_reps * delay
    if mode == "parallel":
        check(judge_ms < bound, f"parallel: judge {judge_ms} ms < {n_reps} reps × {delay} ms = {bound} ms")
    else:
        check(judge_ms >= bound, f"sequential: judge {judge_ms} ms ≥ {n_reps} reps × {delay} ms = {bound} ms")
else:
    print(f"SKIP  timing check (stub delay {delay} ms, judge waits the delay={judge_delayed})")

if fails:
    print(f"e2e: FAIL ({len(fails)} check(s))")
    sys.exit(1)

if require_real:
    called = {(c["kind"], c["name"]) for s in job["stages"] for c in s["tool_calls"]}
    called |= {(r["kind"], r["name"]) for r in audit}
    fake = []
    fake_components = sorted({name for _, name in called if name in stubs})
    if fake_components:
        fake.append(f"stub components called this run: {', '.join(fake_components)}")
    if (report.get("meta") or {}).get("source") == "fixture":
        fake.append("report meta.source is fixture (65_report_fallback filled the contract example)")
    if os.environ.get("E2E_PLACEHOLDER_KEYFRAMES"):
        fake.append("keyframes are placeholders from tests/e2e/placeholder_keyframes.py (D2a3 not merged)")
    if placed:
        fake.append("session file was placed by this script from the contract example (vision is a stub)")
    elif session_code != "200":
        fake.append(f"session file not found (GET /api/sessions/<id> -> {session_code}): pose did not run for real")
    else:
        pose = ((json.loads((work / "session.json").read_text()).get("model")) or {}).get("pose")
        if not pose or "fake" in str(pose).lower():
            fake.append(f"session.model.pose is {pose!r}")
    llm = jsonl(runs / "llm_calls.jsonl")
    if not llm:
        fake.append("no LLM calls logged this run (Coach and Verifier used built-in sentences)")
    elif any(str(r.get("model")).lower() == "fake" for r in llm):
        fake.append("LLM call log has FakeClient rows (model=fake)")
    if (report.get("meta") or {}).get("llm_fallback") is not False:
        fake.append(f"report meta.llm_fallback is {(report.get('meta') or {}).get('llm_fallback')!r}")
    judge_log = jsonl(runs / "judge_calls.jsonl")
    if not judge_log:
        fake.append("no judge call log rows (judge_ask_rep did not reach a model)")
    else:
        models = sorted({f"{r.get('provider')}/{r.get('model')}" for r in judge_log})
        if any("fake" in m.lower() for m in models):
            fake.append(f"judge used a fake model: {', '.join(models)}")
    for line in fake:
        print(f"FAKE  {line}")
    if fake:
        print(f"e2e: FAIL --require-real: {len(fake)} fake part(s) in this run")
        sys.exit(1)
    print("PASS  --require-real: every component called this run is real")

print("e2e: PASS")
PY
