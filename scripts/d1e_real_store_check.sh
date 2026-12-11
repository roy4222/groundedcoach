#!/usr/bin/env bash
# ROY-738：用真的存檔層（ROY-675 的 groundedcoach.store.sessions）經 HTTP 補跑 D1e（ROY-682）驗收 2、4、9。
#
#   bash scripts/d1e_real_store_check.sh [影片檔]
#
# 沒給影片就用 tests/fixtures/llm/synth_video.py 產生 tiny.mp4（682 驗法用的合成影片）。
# runner 是預設的 fixture（回合約的範例報告）；這支驗的是「報告經真存檔層存得進、拿得回、重啟不變」。
#
# 做法：
#   - runs/、data/ 都在 mktemp -d 的暫存資料夾（GC_RUNS_DIR、GC_DATA_DIR 指過去，不碰正式資料）；
#     GC_ENV_FILE=/dev/null，不讀本機 .env。
#   - 後端直接用 .venv 的 python 跑 `-m groundedcoach.api`（等同 `uv run python -m groundedcoach.api`，
#     但拿到的 PID 就是 server 本身）。背景跑、記 PID、每個 server 有看門狗逾時（GC_CHECK_SERVER_TIMEOUT 秒，
#     預設 180，到了送 KILL）；停 server 先送 TERM，10 秒沒停再送 KILL；只 kill 自己記下的 PID。
#   - 只綁 127.0.0.1、用 curl 打真的埠（每次最多 GC_CHECK_CURL_TIMEOUT 秒，預設 10）；
#     回應用 scripts/contract_check.py 驗合約。
#   - 存檔層：報告正本要落在 $GC_DATA_DIR/users/<user_id>/reports/<session_id>.json，
#     索引 users/<user_id>/index.json 有這一組、session_owners/<session_id>.json 記這組是誰的；
#     不能出現舊位置 $GC_RUNS_DIR/reports/。
#
# 輸出：每一項一行 PASS／FAIL，最後一行是總數。
# 暫存資料夾結束時刪掉（只刪自己建的那個）；GC_CHECK_KEEP=1 時留著給人看（回應 JSON、server log 都在裡面）。
# 結束碼：0 全過；1 有一項沒過；2 用法錯誤、環境不對或後端起不來。

set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 2

USER_ID="demo"
EXERCISE="bicep_curl"
SERVER_TIMEOUT="${GC_CHECK_SERVER_TIMEOUT:-180}"
POLL_TIMEOUT="${GC_CHECK_POLL_TIMEOUT:-60}"
CURL_TIMEOUT="${GC_CHECK_CURL_TIMEOUT:-10}"
KEEP="${GC_CHECK_KEEP:-0}"

if [[ $# -gt 1 ]]; then
  echo "usage: bash scripts/d1e_real_store_check.sh [video]" >&2
  exit 2
fi

PY="$(uv run --no-sync python -c 'import sys; print(sys.executable)')" || {
  echo "找不到 uv 環境的 python（先跑 uv sync）" >&2
  exit 2
}

TMP_BASE="${TMPDIR:-/tmp}"
WORK="$(mktemp -d "${TMP_BASE%/}/d1e-real-store.XXXXXX")" || exit 2
RUNS="$WORK/runs"
DATA="$WORK/data"
mkdir -p "$RUNS" "$DATA"

PASS=0
FAIL=0
SERVER_PID=""
WATCHDOG_PID=""

ok() { PASS=$((PASS + 1)); echo "PASS  $*"; }
ng() { FAIL=$((FAIL + 1)); echo "FAIL  $*"; }
check() { # check <說明> <指令…>：指令結束碼 0 → PASS
  local what="$1"; shift
  if "$@"; then ok "$what"; else ng "$what"; fi
}
pyrun() { "$PY" - "$@"; }
hcurl() { curl -s --max-time "$CURL_TIMEOUT" "$@"; }

stop_server() { # stop_server [signal]：只停自己記下的 PID；TERM 10 秒沒停就 KILL
  local sig="${1:-TERM}" i
  if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "-$sig" "$SERVER_PID" 2>/dev/null
    for ((i = 0; i < 100; i++)); do
      kill -0 "$SERVER_PID" 2>/dev/null || break
      sleep 0.1
    done
    if kill -0 "$SERVER_PID" 2>/dev/null; then
      kill -KILL "$SERVER_PID" 2>/dev/null
      sig="$sig, then KILL after 10s"
    fi
    wait "$SERVER_PID" 2>/dev/null
    echo "      stopped server pid=$SERVER_PID (SIG$sig)"
  fi
  if [[ -n "$WATCHDOG_PID" ]] && kill -0 "$WATCHDOG_PID" 2>/dev/null; then
    kill "$WATCHDOG_PID" 2>/dev/null
    wait "$WATCHDOG_PID" 2>/dev/null
  fi
  SERVER_PID=""
  WATCHDOG_PID=""
}

cleanup() {
  stop_server TERM
  if [[ "$KEEP" == "0" ]]; then
    rm -rf "$WORK"
  fi
}
trap cleanup EXIT

start_server() { # start_server <名> [KEY=VALUE…]：起一個後端，設 URL、SERVER_PID
  local name="$1"; shift
  local port
  port="$("$PY" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
  URL="http://127.0.0.1:$port"
  env GC_API_OPEN=1 GC_ENV_FILE=/dev/null GC_RUNS_DIR="$RUNS" GC_DATA_DIR="$DATA" \
    GC_API_PORT="$port" GC_API_LOG_LEVEL=warning "$@" \
    "$PY" -m groundedcoach.api >>"$WORK/$name.log" 2>&1 &
  SERVER_PID=$!
  # 看門狗：逾時還活著就停掉（只停這個 PID）；server 先結束，看門狗也跟著結束
  (
    end=$((SECONDS + SERVER_TIMEOUT))
    while ((SECONDS < end)); do
      sleep 1
      kill -0 "$SERVER_PID" 2>/dev/null || exit 0
    done
    echo "watchdog: server pid=$SERVER_PID 超過 ${SERVER_TIMEOUT}s，送 KILL" >>"$WORK/$name.log"
    kill -KILL "$SERVER_PID"
  ) >/dev/null 2>&1 &
  WATCHDOG_PID=$!
  local i
  for ((i = 0; i < 300; i++)); do
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "server $name exited early; log:" >&2
      cat "$WORK/$name.log" >&2
      exit 2
    fi
    if [[ "$(hcurl -o /dev/null -w '%{http_code}' "$URL/api/health")" == "200" ]]; then
      echo "      server $name: pid=$SERVER_PID $URL (timeout ${SERVER_TIMEOUT}s)"
      return 0
    fi
    sleep 0.1
  done
  echo "server $name not healthy in 30s; log:" >&2
  cat "$WORK/$name.log" >&2
  exit 2
}

json_get() { # json_get <檔> <鍵>
  "$PY" - "$1" "$2" <<'EOF'
import json, sys
try:
    v = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError):  # curl 逾時或回的不是 JSON
    v = None
print(v.get(sys.argv[2]) if isinstance(v, dict) else "")
EOF
}

post_job() { # post_job <輸出檔>：印 HTTP 狀態碼
  hcurl -o "$1" -w '%{http_code}' \
    -F "video=@$VIDEO" --form-string "exercise=$EXERCISE" --form-string "user_id=$USER_ID" \
    "$URL/api/jobs"
}

poll_until() { # poll_until <job_id> <輸出檔> <狀態…>：輪詢到其中一個狀態；記下看過的狀態
  local job_id="$1" out="$2"; shift 2
  local deadline=$((SECONDS + POLL_TIMEOUT)) state seen=""
  while ((SECONDS < deadline)); do
    hcurl -o "$out" "$URL/api/jobs/$job_id"
    state="$(json_get "$out" state)"
    [[ "$seen" == *"$state"* ]] || seen="$seen $state"
    for want in "$@"; do
      if [[ "$state" == "$want" ]]; then
        echo "      states seen:$seen"
        return 0
      fi
    done
    sleep 0.1
  done
  echo "      timeout; states seen:$seen"
  return 1
}

contract() { # contract <schema> <檔>
  echo "      \$ uv run --no-sync python scripts/contract_check.py --schema $1 ${2#"$WORK"/}"
  uv run --no-sync python scripts/contract_check.py --schema "$1" "$2" | sed 's/^/      /'
  local rc=${PIPESTATUS[0]}
  echo "      rc=$rc"
  return "$rc"
}

sha() { shasum -a 256 "$1" | cut -d' ' -f1; }

# ---- 0：環境 ----------------------------------------------------------------------------

echo "== 0 環境：commit $(git rev-parse --short HEAD) on $(hostname -s)"
STORE_FILE="$("$PY" -c 'import groundedcoach.store.sessions as m; print(m.__file__)')"
echo "      groundedcoach.store.sessions = ${STORE_FILE#"$ROOT"/}"
check "存檔層是 repo 裡真的 src/groundedcoach/store/sessions.py（不是測試替身）" \
  test "$STORE_FILE" = "$ROOT/src/groundedcoach/store/sessions.py"

if [[ $# -eq 1 ]]; then
  VIDEO="$1"
  [[ -f "$VIDEO" ]] || { echo "影片不存在：$VIDEO" >&2; exit 2; }
else
  VIDEO="$WORK/tiny.mp4"
  "$PY" -c 'import sys; from pathlib import Path; from tests.fixtures.llm.synth_video import write_synth_mp4; write_synth_mp4(Path(sys.argv[1]), seconds=0.5, fps=10, w=160, h=120)' "$VIDEO" || exit 2
fi
echo "      video: $(basename "$VIDEO") ($(wc -c <"$VIDEO" | tr -d ' ') bytes)"

# ---- 2：上傳 → 202 → 輪詢到 done → 合約 → 報告經真存檔層拿得到 ----------------------------

echo "== 2 上傳、輪詢、拿報告（真存檔層）"
start_server a GC_API_FIXTURE_DELAY_MS=20  # 每則事件慢 20 ms：輪詢看得到 running 的中間快照
echo "      \$ curl -s --max-time $CURL_TIMEOUT -o post.json -w '%{http_code}' -F video=@$(basename "$VIDEO") --form-string exercise=$EXERCISE --form-string user_id=$USER_ID $URL/api/jobs"
CODE="$(post_job "$WORK/post.json")"
echo "      -> $CODE $(cat "$WORK/post.json")"
check "POST /api/jobs 回 202" test "$CODE" = "202"
JOB1="$(json_get "$WORK/post.json" job_id)"
check "回應有 job_id" test -n "$JOB1"

echo "      \$ curl -s --max-time $CURL_TIMEOUT $URL/api/jobs/$JOB1   （每 0.1 秒一次）"
check "輪詢 GET /api/jobs/<job_id> 到 done" poll_until "$JOB1" "$WORK/job.json" "done" "failed"
check "job state=done" test "$(json_get "$WORK/job.json" state)" = "done"
check "job_status 過合約" contract job_status "$WORK/job.json"

SID="$(json_get "$WORK/job.json" session_id)"
echo "      \$ curl -s --max-time $CURL_TIMEOUT -o report.json -w '%{http_code}' $URL/api/sessions/$SID/report"
CODE="$(hcurl -o "$WORK/report.json" -w '%{http_code}' "$URL/api/sessions/$SID/report")"
echo "      -> $CODE ($(wc -c <"$WORK/report.json" | tr -d ' ') bytes)"
check "GET /api/sessions/<session_id>/report 回 200" test "$CODE" = "200"
check "report 過合約" contract report "$WORK/report.json"

echo "      存檔層的檔案："
(cd "$DATA" && find . -type f | sort | sed 's/^/        /')
store_ok() {
  pyrun "$DATA" "$RUNS" "$USER_ID" "$SID" "$WORK/report.json" <<'EOF'
import json, sys
from pathlib import Path
data, runs, user, sid, http_report = Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:5], Path(sys.argv[5])
problems = []
saved = data / "users" / user / "reports" / f"{sid}.json"
if not saved.is_file():
    problems.append(f"沒有報告正本 {saved.relative_to(data)}")
elif json.loads(saved.read_text("utf-8")) != json.loads(http_report.read_text("utf-8")):
    problems.append("報告正本和 HTTP 回的不一樣")
index = data / "users" / user / "index.json"
rows = json.loads(index.read_text("utf-8")) if index.is_file() else []
hits = [r for r in rows if r.get("session_id") == sid]
if len(hits) != 1 or hits[0].get("report_available") is not True:
    problems.append(f"索引 users/{user}/index.json 沒有剛好一列 {sid}（report_available=true）：{hits}")
owner = data / "session_owners" / f"{sid}.json"
if not owner.is_file() or json.loads(owner.read_text("utf-8")).get("user_id") != user:
    problems.append(f"session_owners/{sid}.json 沒記 user_id={user}")
if (runs / "reports").exists():
    problems.append("出現舊位置 runs/reports/（報告正本應只在存檔層）")
for p in problems:
    print("      " + p)
if not problems:
    print(f"      users/{user}/reports/{sid}.json == HTTP 回應；index.json 1 列；session_owners 記 {user}")
sys.exit(1 if problems else 0)
EOF
}
check "報告正本真的存進存檔層（users/<user>/reports、index、session_owners）" store_ok
STORE_SHA_BEFORE="$(sha "$DATA/users/$USER_ID/reports/$SID.json" 2>/dev/null)"

# ---- 9：步驟清單的欄位；報告 trace 和步驟清單一致 ---------------------------------------

echo "== 9 步驟清單與報告的 trace"
trace_ok() {
  pyrun "$WORK/job.json" "$WORK/report.json" <<'EOF'
import json, sys
job = json.load(open(sys.argv[1], encoding="utf-8"))
rep = json.load(open(sys.argv[2], encoding="utf-8"))
problems = []
print(f"      {'id':<10} {'state':<8} {'ms':>5}  progress        tool_calls")
for s in job["stages"]:
    for k in ("id", "name", "state", "ms", "progress", "tool_calls"):
        if k not in s:
            problems.append(f"stage {s.get('id')} 少 {k}")
    for c in s.get("tool_calls", []):
        for k in ("name", "ms", "ok"):
            if k not in c:
                problems.append(f"stage {s.get('id')} 的 tool_call 少 {k}")
    prog = s.get("progress")
    prog_s = f"{prog['current']}/{prog['total']}" if prog else "-"
    calls = ", ".join(f"{c['name']}({c['ms']}ms,{'ok' if c['ok'] else 'NG'})" for c in s.get("tool_calls", []))
    print(f"      {s['id']:<10} {s['state']:<8} {s['ms']!s:>5}  {prog_s:<15} {calls[:70] or '-'}")
trace = rep.get("trace") or {}
print(f"      trace: job_id={trace.get('job_id')} total_ms={trace.get('total_ms')} stages={len(trace.get('stages') or [])}")
if trace.get("job_id") != job["job_id"]:
    problems.append("trace.job_id 和 job 不同")
if trace.get("total_ms") != job["total_ms"]:
    problems.append("trace.total_ms 和 job 不同")
if trace.get("stages") != job["stages"]:
    problems.append("trace.stages 和 GET /api/jobs 的步驟清單不一致")
for p in problems:
    print("      " + p)
sys.exit(1 if problems else 0)
EOF
}
check "每步有 id、名稱、狀態、毫秒、進度、MCP 呼叫（名稱、毫秒、成不成功）；trace 有 job_id、total_ms、stages 且和步驟清單一致" trace_ok

# ---- 4：重啟後報告 sha256 不變；重啟時還在 running 的 job 變 failed（interrupted）-------------

echo "== 4 重啟"
SHA_BEFORE="$(sha "$WORK/report.json")"
stop_server TERM

start_server b GC_API_FIXTURE_DELAY_MS=300
CODE="$(post_job "$WORK/post2.json")"
JOB2="$(json_get "$WORK/post2.json" job_id)"
echo "      POST -> $CODE job_id=$JOB2（每則事件慢 300 ms）"
check "第二個 job 停在 running" poll_until "$JOB2" "$WORK/job2_running.json" running
stop_server KILL
STATE_ON_DISK="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["status"]["state"])' "$RUNS/jobs/$JOB2.json")"
check "kill -9 後 job 檔裡還是 running（模擬當機）" test "$STATE_ON_DISK" = "running"

start_server c
hcurl -o "$WORK/report_after.json" "$URL/api/sessions/$SID/report"
SHA_AFTER="$(sha "$WORK/report_after.json")"
echo "      report sha256 before=$SHA_BEFORE"
echo "      report sha256 after =$SHA_AFTER"
check "重啟後 GET report 回同一份（sha256 相同）" test "$SHA_BEFORE" = "$SHA_AFTER"
STORE_SHA_AFTER="$(sha "$DATA/users/$USER_ID/reports/$SID.json" 2>/dev/null)"
echo "      store file sha256 before=$STORE_SHA_BEFORE after=$STORE_SHA_AFTER"
same_store_sha() { [[ -n "$STORE_SHA_BEFORE" && "$STORE_SHA_BEFORE" == "$STORE_SHA_AFTER" ]]; }
check "存檔層的報告檔重啟前後不變" same_store_sha

hcurl -o "$WORK/job2_after.json" "$URL/api/jobs/$JOB2"
echo "      GET /api/jobs/$JOB2 -> state=$(json_get "$WORK/job2_after.json" state) error=$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["error"])' "$WORK/job2_after.json")"
interrupted_ok() {
  pyrun "$WORK/job2_after.json" <<'EOF'
import json, sys
st = json.load(open(sys.argv[1], encoding="utf-8"))
ok = st["state"] == "failed" and (st.get("error") or {}).get("code") == "interrupted"
ok = ok and all(s["state"] != "running" for s in st["stages"])
sys.exit(0 if ok else 1)
EOF
}
check "重啟時還在 running 的 job 變 failed、原因 interrupted，沒有留 running 的站" interrupted_ok
check "interrupted 的 job_status 過合約" contract job_status "$WORK/job2_after.json"
check "啟動 log 有 marked 1 interrupted job(s) failed" grep -q "marked 1 interrupted job(s) failed" "$WORK/c.log"
stop_server TERM

if [[ "$KEEP" == "1" ]]; then
  echo "d1e_real_store_check: $PASS PASS, $FAIL FAIL  (workdir kept: $WORK)"
else
  echo "d1e_real_store_check: $PASS PASS, $FAIL FAIL"
fi
[[ "$FAIL" -eq 0 ]]
