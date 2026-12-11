#!/usr/bin/env bash
# X7a（ROY-659）跨機器兩組：在 Pi 開小 server → tailscale serve 開給 tailnet → 這台量四組 → 收尾。
# 在 Mac mini（或任何在 tailnet 上、ssh 得到 Pi 的機器）的 repo 根目錄跑：
#
#   export GC_PI_SSH='<user>@<host>'     # 只放 shell，不進 repo
#   bash experiments/X7a_mcp_parallel/run_remote.sh --remote-machine "Raspberry Pi 5 8GB"
#   bash experiments/X7a_mcp_parallel/run_remote.sh --dry-run      # 只印步驟，不連 Pi
#
# 參數（都有預設）：
#   --rounds N           每組幾輪（預設 30，另加 1 輪暖機）
#   --targets LIST       預設 inproc,http,proxy,direct（四組同一次交錯跑，條件才一樣）
#   --remote-machine S   別台的機器欄（預設 "Raspberry Pi 5"）
#   --pi-root PATH       Pi 上的部署資料夾，相對 Pi 的家目錄（預設 fitness_coach/gc-final）
#   --port N             小 server 在 Pi 上聽的埠，只聽 127.0.0.1（預設 8790）
#   --serve-port N       tailscale serve 對 tailnet 開的 HTTPS 埠（預設 8443）
#   --max-seconds N      Pi 上小 server 的壽命，忘了收也會自己結束（預設 1800）
#   --out FILE           原始 JSON（預設 experiments/X7a_mcp_parallel/raw/<開始時間>_remote.json）
#
# 規矩（Boss 12/10）：Pi 上的程式只聽 127.0.0.1；對 tailnet 只用 tailscale serve，不開 Funnel。
# 收尾只關自己開的那一條 serve（--https=<serve-port> off）、只停自己記下的 PID（先確認那個 PID
# 的指令列是這次的暫存資料夾），不用 tailscale serve reset、不按名稱殺程序；暫存資料夾刪掉。
# 不管量測成功、失敗或被 Ctrl-C，收尾都會跑，最後印「收尾證據」：貼到票上（驗收第 4 條）。
# token 每次隨機產生，只在這個 shell 的環境變數與 ssh 的 stdin，不印、不寫檔；網址不進 JSON。
#
# 結束碼：0 量完而且收乾淨；1 量測失敗；2 參數或前置檢查不過（沒動 Pi）；
#         3 量完但收尾沒收乾淨（看收尾證據）；130 被中斷。
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO"

ROUNDS=30
TARGETS="inproc,http,proxy,direct"
REMOTE_MACHINE="Raspberry Pi 5"
PI_ROOT="fitness_coach/gc-final"
PORT=8790
SERVE_PORT=8443
MAX_SECONDS=1800
OUT=""
DRY=0

die() { echo "run_remote: $*" >&2; exit 2; }
need_arg() { [[ $# -ge 2 && -n "$2" ]] || die "$1 要給值"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rounds) need_arg "$@"; ROUNDS="$2"; shift 2 ;;
    --targets) need_arg "$@"; TARGETS="$2"; shift 2 ;;
    --remote-machine) need_arg "$@"; REMOTE_MACHINE="$2"; shift 2 ;;
    --pi-root) need_arg "$@"; PI_ROOT="$2"; shift 2 ;;
    --port) need_arg "$@"; PORT="$2"; shift 2 ;;
    --serve-port) need_arg "$@"; SERVE_PORT="$2"; shift 2 ;;
    --max-seconds) need_arg "$@"; MAX_SECONDS="$2"; shift 2 ;;
    --out) need_arg "$@"; OUT="$2"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
    *) die "不認得的參數 $1（--help 看用法）" ;;
  esac
done

is_uint() { [[ "$1" =~ ^[0-9]+$ ]]; }
is_uint "$ROUNDS" && [[ "$ROUNDS" -ge 1 ]] || die "--rounds 要是 ≥ 1 的整數"
for p in "$PORT" "$SERVE_PORT"; do
  is_uint "$p" && [[ "$p" -ge 1024 && "$p" -le 65535 ]] || die "埠要是 1024–65535 的整數，拿到 $p"
done
[[ "$PORT" != "$SERVE_PORT" ]] || die "--port 和 --serve-port 不能一樣"
is_uint "$MAX_SECONDS" && [[ "$MAX_SECONDS" -ge 120 ]] || die "--max-seconds 要是 ≥ 120 的整數"
[[ "$PI_ROOT" =~ ^[A-Za-z0-9._/-]+$ && "$PI_ROOT" != /* && "$PI_ROOT" != *..* ]] \
  || die "--pi-root 要是 Pi 家目錄底下的相對路徑（英數 . _ / -），拿到 $PI_ROOT"
[[ "$TARGETS" =~ ^[a-z]+(,[a-z]+)*$ ]] || die "--targets 要是逗號分隔的名字，拿到 $TARGETS"
HAS_REMOTE=0
IFS=',' read -r -a TLIST <<<"$TARGETS"
for t in "${TLIST[@]}"; do
  case "$t" in
    inproc|http) ;;
    proxy|direct) HAS_REMOTE=1 ;;
    *) die "--targets 只能是 inproc,http,proxy,direct 的組合，拿到 $TARGETS" ;;
  esac
done
[[ "$HAS_REMOTE" == 1 ]] || die "--targets 至少要有 proxy 或 direct"

STAMP="$(date +%Y%m%dT%H%M%S)"
[[ -n "$OUT" ]] || OUT="experiments/X7a_mcp_parallel/raw/${STAMP}_remote.json"
RUNDIR="$PI_ROOT/.tmp/x7a-$STAMP-$$"   # Pi 上這次的暫存資料夾（相對 Pi 的家目錄）
SERVER_SRC="experiments/X7a_mcp_parallel/bench_server.py"
q() { printf '%q' "$1"; }

if [[ "$DRY" == 1 ]]; then
  cat <<EOF
# dry-run：只印步驟，不連 Pi（<…> 是執行時才拿到的值，不會印出來）
1. 前置檢查（ssh \$GC_PI_SSH）：$PI_ROOT/.venv/bin/python 有 fastmcp；127.0.0.1:$PORT 沒人聽；
   tailscale serve 的 $SERVE_PORT 沒人用；讀 Pi 在 tailnet 上的名稱 <pi>.<tailnet>.ts.net
2. 這台產生測試 token（secrets.token_urlsafe(32)），只放環境變數 GC_BENCH_TOKEN
3. 複製 $SERVER_SRC → Pi:$RUNDIR/bench_server.py
4. Pi：token 走 stdin，nohup setsid .venv/bin/python $RUNDIR/bench_server.py --port $PORT --max-seconds $MAX_SECONDS；
   用 ss 抓真正在聽 $PORT 的 PID 記下
5. Pi：tailscale serve --bg --https=$SERVE_PORT http://127.0.0.1:$PORT
6. 這台：tailscale ping 看 direct 或 relay（只記這個字，不記位址）
7. 這台：uv run python scripts/bench_mcp.py --rounds $ROUNDS --targets $TARGETS --pipeline-jobs 0 \\
     --remote https://<pi>.<tailnet>.ts.net:$SERVE_PORT/mcp --remote-machine "$REMOTE_MACHINE" \\
     --network "tailnet <direct|relay>, via tailscale serve (TLS)" --out $OUT
8. 收尾（一定跑，收尾中不理會 Ctrl-C）：Pi tailscale serve --https=$SERVE_PORT off；
   kill 這次的 PID（記下的、pidfile 的、在聽 $PORT 的，都先確認指令列是 $RUNDIR）；
   rm -r $RUNDIR；印 tailscale serve status、ps -p <PID>、ls $RUNDIR（收尾證據），再確認 $SERVE_PORT、$PORT 都空了
EOF
  exit 0
fi

[[ -n "${GC_PI_SSH:-}" ]] || die "要先 export GC_PI_SSH='<user>@<host>'（只放 shell，不進 repo）"
command -v ssh >/dev/null || die "這台沒有 ssh"
command -v uv >/dev/null || die "這台沒有 uv（PATH 加上 ~/.local/bin？）"
TS_LOCAL="$(command -v tailscale || true)"
[[ -n "$TS_LOCAL" || ! -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]] \
  || TS_LOCAL=/Applications/Tailscale.app/Contents/MacOS/Tailscale
[[ -f "$SERVER_SRC" ]] || die "找不到 $SERVER_SRC（要在 repo 根目錄跑）"

pi() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$GC_PI_SSH" "$@"; }

# Pi 上的檢查，印 key=value；前置檢查與收尾的最後確認共用（用 Python 讀 JSON，不靠各家 grep 的方言）。
# heredoc 放在函式裡、不放在 $( ) 裡：macOS 內建的 bash 3.2 解析 $( ) 裡的 heredoc 有問題。
pi_probe() {
  pi "cd $(q "$PI_ROOT") && .venv/bin/python - $(q "$PORT") $(q "$SERVE_PORT")" <<'PY'
import importlib.metadata as md, json, os, socket, subprocess, sys
port, serve_port = int(sys.argv[1]), sys.argv[2]
s = socket.socket()
try:
    busy = s.connect_ex(("127.0.0.1", port)) == 0
finally:
    s.close()
sv = subprocess.run(["tailscale", "serve", "status", "--json"], capture_output=True, text=True)
cfg = json.loads(sv.stdout or "{}") if sv.returncode == 0 else {}
used = set((cfg.get("TCP") or {}).keys()) | {k.rsplit(":", 1)[-1] for k in (cfg.get("Web") or {})}
st = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True)
dns = json.loads(st.stdout)["Self"]["DNSName"].rstrip(".") if st.returncode == 0 else ""
print("fastmcp=" + md.version("fastmcp"))
print("mcp=" + md.version("mcp"))
print("dns=" + dns)
print("port_busy=" + str(int(busy)))
print("serve_port_busy=" + str(int(serve_port in used)))
print("serve_status_rc=" + str(sv.returncode))
print("tmp_exists=" + str(int(os.path.isdir(".tmp"))))
PY
}
field() { sed -n "s/^$1=//p" <<<"$2" | head -n1; }

# ---- 1. 前置檢查（還沒動 Pi 上任何東西） ---------------------------------------------------
PRE="$(pi_probe)" || die "前置檢查失敗（ssh、$PI_ROOT/.venv 其中一個不行）；Pi 上沒有動任何東西"
PI_DNS="$(field dns "$PRE")"
[[ -n "$PI_DNS" ]] || die "讀不到 Pi 在 tailnet 上的名稱（tailscale status 失敗？）"
[[ "$(field port_busy "$PRE")" == 0 ]] || die "Pi 上 127.0.0.1:$PORT 已經有人在聽：換 --port"
[[ "$(field serve_status_rc "$PRE")" == 0 ]] || die "Pi 上 tailscale serve status 失敗（權限？）"
[[ "$(field serve_port_busy "$PRE")" == 0 ]] \
  || die "Pi 上 tailscale serve 的 $SERVE_PORT 已經在用：換 --serve-port（不動別人的設定）"
TMP_EXISTED="$(field tmp_exists "$PRE")"
echo "run_remote: Pi fastmcp=$(field fastmcp "$PRE") mcp=$(field mcp "$PRE")；本機 $(uv run --no-sync python -c 'import importlib.metadata as m; print("fastmcp=" + m.version("fastmcp"), "mcp=" + m.version("mcp"))')"

# ---- 收尾：從這裡開始動 Pi，不管怎麼結束都要跑 ----------------------------------------------
# 每個旗標都在「動 Pi 之前」就設：ssh 在 Pi 做完、回應卻斷掉（或剛好按 Ctrl-C）時也收得到。
START_PID=""   # 啟動時的 $!
PI_PID=""      # ss 看到在聽 $PORT、指令列是這次暫存資料夾的 PID
SERVE_ON=0
DIR_MADE=0
CLEANED=0
# Pi 上的小函式：這個 PID 的指令列是不是這次暫存資料夾裡的 bench_server.py
OURS_FN="ours() { [ -r /proc/\$1/cmdline ] && tr '\\0' ' ' < /proc/\$1/cmdline | grep -qF $(q "$RUNDIR/bench_server.py"); };"
cleanup() {
  [[ "$CLEANED" == 1 ]] && return 0
  CLEANED=1
  trap '' INT TERM HUP   # 收尾中再按 Ctrl-C 也不中斷；ssh 會繼承「忽略」
  local ok=1 killed="" post pid
  echo "---- 收尾證據（貼到票上；含主機名，不要進 repo）----"
  if [[ "$SERVE_ON" == 1 ]]; then
    # 失敗先不算：可能 serve 根本沒開成；最後用 serve status 判斷
    pi "tailscale serve --https=$SERVE_PORT off" >/dev/null 2>&1 || true
  fi
  if [[ "$DIR_MADE" == 1 ]]; then
    # 候選：本機記下的兩個 PID、Pi 上 pidfile 的、正在聽 $PORT 的。只停指令列是這次暫存資料夾的。
    killed="$(pi "$OURS_FN
      cands=\"$START_PID $PI_PID \$(cat $(q "$RUNDIR")/server.pid 2>/dev/null) \$(ss -ltnpH 'sport = :$PORT' 2>/dev/null | sed -n 's/.*pid=\\([0-9]*\\).*/\\1/p')\"
      seen=' '
      for pid in \$cands; do
        case \"\$seen\" in *\" \$pid \"*) continue ;; esac
        seen=\"\$seen\$pid \"
        if ours \$pid; then
          kill \$pid; for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 \$pid 2>/dev/null || break; sleep 0.5; done
          kill -0 \$pid 2>/dev/null && kill -9 \$pid
          echo \$pid
        fi
      done
      tail -n 5 $(q "$RUNDIR")/server.log 2>/dev/null | sed 's/^/pi server.log: /' >&2
      rm -rf $(q "$RUNDIR")")" || ok=0
    # .tmp 是這次才建的就收掉（空的才刪；原本就有的不動）
    [[ "$TMP_EXISTED" == 1 ]] || pi "rmdir $(q "$PI_ROOT/.tmp") 2>/dev/null; true"
  fi
  echo "\$ tailscale serve status   (Pi)"
  pi "tailscale serve status" || true
  # shellcheck disable=SC2086  # 故意拆成多個 PID
  for pid in $(printf '%s\n' $START_PID $PI_PID $killed | grep -E '^[0-9]+$' | sort -u); do
    echo "\$ ps -p $pid -o pid,args   (Pi)"
    if pi "ps -p $pid -o pid,args"; then ok=0; else echo "pid $pid gone"; fi
  done
  echo "\$ ls $RUNDIR   (Pi)"
  if pi "ls -d $(q "$RUNDIR")" 2>/dev/null; then ok=0; else echo "$RUNDIR gone"; fi
  post="$(pi_probe 2>/dev/null)" || post=""
  if [[ "$(field serve_port_busy "$post")" != 0 ]]; then
    ok=0; echo "run_remote: Pi 上 tailscale serve 的 $SERVE_PORT 還在（或查不到）" >&2
  fi
  if [[ "$(field port_busy "$post")" != 0 ]]; then
    ok=0; echo "run_remote: Pi 上 127.0.0.1:$PORT 還有人在聽（或查不到）" >&2
  fi
  echo "---- 收尾證據結束 ----"
  [[ "$ok" == 1 ]]
}
on_signal() { echo "run_remote: 中斷，收尾中" >&2; cleanup; exit 130; }
trap on_signal INT TERM HUP
trap cleanup EXIT

# ---- 2–4. token、複製小 server、啟動 ----------------------------------------------------
GC_BENCH_TOKEN="$(uv run --no-sync python -c 'import secrets; print(secrets.token_urlsafe(32))')"
[[ ${#GC_BENCH_TOKEN} -ge 40 ]] || { echo "run_remote: 產生 token 失敗" >&2; exit 1; }
export GC_BENCH_TOKEN
DIR_MADE=1
pi "mkdir -p $(q "$RUNDIR") && cat > $(q "$RUNDIR")/bench_server.py" < "$SERVER_SRC" \
  || { echo "run_remote: 複製小 server 失敗" >&2; exit 1; }
T_START=$(date +%s)
# read 要先做完再丟背景：寫成 `read && … && nohup … &` 時整串都進背景，背景的 stdin 是
# /dev/null，read 讀不到 token，小 server 根本沒起來。$! 也寫進 Pi 上的 pidfile，收尾時用得到。
START_PID="$(pi "read -r GC_BENCH_TOKEN || exit 1; export GC_BENCH_TOKEN;
    nohup setsid $(q "$PI_ROOT")/.venv/bin/python $(q "$RUNDIR")/bench_server.py --port $PORT --max-seconds $MAX_SECONDS \
      > $(q "$RUNDIR")/server.log 2>&1 < /dev/null &
    echo \$! > $(q "$RUNDIR")/server.pid; echo \$!" <<<"$GC_BENCH_TOKEN")"
[[ "$START_PID" =~ ^[0-9]+$ ]] || { START_PID=""; echo "run_remote: 啟動小 server 失敗" >&2; exit 1; }
# 用 ss 抓真正在聽的 PID（不只信 $!：外層可能是 setsid／nohup），而且指令列要是這次的暫存資料夾
PI_PID="$(pi "$OURS_FN for i in \$(seq 60); do
    pid=\$(ss -ltnpH 'sport = :$PORT' 2>/dev/null | sed -n 's/.*pid=\\([0-9]*\\).*/\\1/p' | head -n1)
    [ -n \"\$pid\" ] && ours \$pid && { echo \$pid; exit 0; }; sleep 0.5; done; exit 1")" \
  || { PI_PID=""; echo "run_remote: 小 server 30 秒內沒在 127.0.0.1:$PORT 聽（log 見收尾證據）" >&2; exit 1; }
echo "run_remote: Pi 小 server pid=$PI_PID（只聽 127.0.0.1:$PORT）"

# ---- 5. tailscale serve ------------------------------------------------------------------
SERVE_ON=1
pi "tailscale serve --bg --https=$SERVE_PORT http://127.0.0.1:$PORT" >/dev/null \
  || { echo "run_remote: tailscale serve 失敗（Pi 上要 tailscale set --operator）" >&2; exit 1; }

# ---- 6. 直連或中繼 -------------------------------------------------------------------------
path_word() {
  [[ -n "$TS_LOCAL" ]] || { echo "path not checked (no tailscale CLI here)"; return; }
  local line
  line="$("$TS_LOCAL" ping -c 5 "$PI_DNS" 2>/dev/null | tail -n1)"
  case "$line" in
    *"via DERP"*) echo relay ;;
    *" via "*) echo direct ;;
    *) echo "path unknown (tailscale ping got no pong)" ;;
  esac
}
PATH_BEFORE="$(path_word)"
echo "run_remote: tailnet path before = $PATH_BEFORE"

# ---- 7. 量 --------------------------------------------------------------------------------
# 量測的上限從 Pi 上小 server 還剩的壽命算（它從啟動就開始倒數），留 30 秒收尾
BUDGET=$((MAX_SECONDS - ($(date +%s) - T_START) - 30))
[[ "$BUDGET" -ge 60 ]] || { echo "run_remote: 小 server 的壽命剩不到 90 秒：加大 --max-seconds" >&2; exit 1; }
export GC_BENCH_REMOTE="https://$PI_DNS:$SERVE_PORT/mcp"
uv run --no-sync python scripts/bench_mcp.py --rounds "$ROUNDS" --targets "$TARGETS" \
  --pipeline-jobs 0 --remote-machine "$REMOTE_MACHINE" \
  --network "tailnet $PATH_BEFORE, via tailscale serve (TLS)" \
  --max-seconds "$BUDGET" --out "$OUT"
RC=$?
echo "run_remote: bench exit=$RC out=$OUT tailnet path after = $(path_word)"

# ---- 8. 收尾 ------------------------------------------------------------------------------
trap - EXIT
if ! cleanup; then
  echo "run_remote: 收尾沒收乾淨（看上面的收尾證據）" >&2
  exit 3
fi
exit "$RC"
