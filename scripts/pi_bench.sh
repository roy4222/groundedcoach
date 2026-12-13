#!/usr/bin/env bash
# Pi 端到端量測（AC-47／48、ROY-668 步驟 2）。每支影片 × 每個後端 × 每種核心數跑一次
# `gc analyze --max-fps 30`，前後各量溫度與節流旗標，CPU 與記憶體從 /proc 讀 analyze 程序本身。
#   bash scripts/pi_bench.sh --dry-run [同下的參數]
#   bash scripts/pi_bench.sh --videos fixed_clip=/path/a.mp4,b.mp4 [--exercise bicep_curl] \
#     [--backends mediapipe:heavy,mediapipe:full,movenet:thunder] [--cores 2,4]
# --videos：逗號分隔，每項 `代稱=路徑` 或只有路徑；相對路徑相對 GC_VIDEO_DIR。沒給（或給了空字串，
#   例如遠端展開的 `--videos $GC_BENCH_VIDEO`）⇒ 用 GC_BENCH_VIDEO（代稱 GC_BENCH_LABEL），再沒有就用
#   GC_BENCH_VIDEOS；都沒設時讀私有的 ${GC_BENCH_ENV}（預設 <部署根>/private/bench.env，不進 repo）。
#   沒有預設影片：都找不到 ⇒ 結束碼 2。CSV 的 video 欄寫代稱（沒代稱才寫檔名），不寫路徑。
# --backends：`mediapipe[:heavy|full|lite]`、`movenet[:thunder|lightning]`、`fake`；沒給 ⇒ 照現在的設定
#   （GC_POSE_BACKEND 等）。給了就設 GC_POSE_BACKEND（和 GC_MEDIAPIPE_MODEL／GC_MOVENET_VARIANT），並把
#   舊變數 GC_POSE_MODEL 設成空字串，免得 .env 裡的舊值蓋掉。
# --cores：逗號分隔的核心數（例 2,4）；每個值 N ⇒ `taskset -c 0-(N-1)` 限制整個程序，且 GC_ORT_THREADS=N
#   （MoveNet 的 ORT 執行緒）。沒有 taskset 時只設 GC_ORT_THREADS，stderr 提示。沒給 ⇒ 不限制。
# 動作順序：--exercise → 上一層資料夾名 → 檔名第一個 _ 前的字（後兩者要
#   src/groundedcoach/exercises/<名>/rules.json 存在才採用）→ 都推不出用 squat（只量 FPS，stderr 提示）。
# Python：GC_PYTHON → ./.venv → ../.venv（Pi 的部署版面：app/ 旁邊）→ uv 的 venv → python3。
#   用 ../.venv 時，快取照部署腳本指到部署根（不寫 ~/.cache），GC_MODEL_DIR 預設 <部署根>/models
#   （和 deploy/pi/start.sh 相同）；已設的都不蓋。
# 輸出 $GC_RUNS_DIR/pi_bench/<ts>.csv（欄位見 groundedcoach.eval.pi_probe.BENCH_FIELDS）、
#   <ts>.vcgencmd.txt（vcgencmd 原始輸出）、<ts>.videos.txt（代稱、sha256、解析度、fps、幀數）、
#   <ts>.proc.jsonl（每次 analyze 的牆鐘秒數、CPU、記憶體、核心數、當時的 loadavg）。
# GC_BENCH_COOLDOWN：兩次 analyze 之間停幾秒（預設 0；量整張表時讓溫度回落）。
# 沒有 vcgencmd 溫度欄寫 TBD；沒有 /proc（Mac）CPU、記憶體寫 TBD；spinning 欄固定 0
# （make_session_options 固定關 spinning，可用 `gc analyze --print-ort-config` 對）。
# --soak-min M（連跑，驗收第 7 條第三張表）：不跑 analyze；後端要先用 deploy/pi/start.sh 起好，
#   經本機 API 反覆上傳第一支影片（一次一支，跑滿 M 分鐘、最後一支跑完才停），每 GC_SOAK_INTERVAL
#   秒（預設 30）記溫度、get_throttled、後端程序樹的 CPU／記憶體。後端與模型用後端自己的設定，所以
#   不能和 --backends／--cores 一起給。網址 GC_SOAK_URL（預設 http://127.0.0.1:<run/gc-backend.state
#   的 port，否則 GC_API_PORT 或 8080>），pid 讀 <部署根>/run/gc-backend.pid；後端要示範碼時放
#   GC_BENCH_API_KEY（不印、不寫檔）。輸出 <ts>.soak.csv、<ts>.soak_jobs.csv、<ts>.soak.vcgencmd.txt、
#   <ts>.videos.txt。上傳的影片和報告留在後端的 runs／data 底下（不刪）。
# 結束碼：0 全部跑完（連跑：跑滿且每支都 done）；1 某次 analyze／上傳失敗；2 參數或設定錯（連跑：
#   後端沒起來）。
set -u
cd "$(dirname "$0")/.." || exit 2

VIDEOS=""; DRY=0; EXERCISE=""; MAXFPS=30; BACKENDS=""; CORES=""; SOAK_MIN=""
while [ $# -gt 0 ]; do
  case "$1" in
    --videos|--exercise|--backends|--cores|--soak-min)
      opt="$1"; val=""
      # 下一個是別的選項（或沒有）⇒ 這個選項的值是空的，不吃掉下一個參數
      if [ $# -ge 2 ] && [ "${2#--}" = "$2" ]; then val="$2"; shift 2; else shift 1; fi
      case "$opt" in
        --videos) VIDEOS="$val" ;;
        --exercise) EXERCISE="$val" ;;
        --backends) BACKENDS="$val" ;;
        --cores) CORES="$val" ;;
        --soak-min) SOAK_MIN="$val"; [ -n "$val" ] || SOAK_MIN="missing" ;;
      esac ;;
    --dry-run) DRY=1; shift ;;
    *) echo "pi_bench: 未知參數 $1" >&2; exit 2 ;;
  esac
done

# ---- 參數檢查（不跑任何東西之前）----
IFS=',' read -r -a BACKEND_LIST <<< "${BACKENDS}"
[ ${#BACKEND_LIST[@]} -eq 0 ] && BACKEND_LIST=("")
for b in "${BACKEND_LIST[@]}"; do
  case "$b" in
    ""|fake|mediapipe|mediapipe:heavy|mediapipe:full|mediapipe:lite|movenet|movenet:thunder|movenet:lightning) ;;
    *) echo "pi_bench: 不認得的後端 ${b}（mediapipe[:heavy|full|lite]、movenet[:thunder|lightning]、fake）" >&2; exit 2 ;;
  esac
done
IFS=',' read -r -a CORE_LIST <<< "${CORES}"
[ ${#CORE_LIST[@]} -eq 0 ] && CORE_LIST=("")
for c in "${CORE_LIST[@]}"; do
  case "$c" in
    "") ;;
    *[!0-9]*|0*) echo "pi_bench: --cores 要正整數，收到 $c" >&2; exit 2 ;;
  esac
done

if [ -n "$SOAK_MIN" ]; then
  [[ "$SOAK_MIN" =~ ^[0-9]+([.][0-9]+)?$ ]] && [[ "$SOAK_MIN" =~ [1-9] ]] \
    || { echo "pi_bench: --soak-min 要大於 0 的分鐘數，收到 $SOAK_MIN" >&2; exit 2; }
  [ -z "$BACKENDS$CORES" ] \
    || { echo "pi_bench: --soak-min 用後端自己的設定，不能和 --backends／--cores 一起給" >&2; exit 2; }
fi

DEPLOY_ROOT="${GC_DEPLOY_ROOT:-$HOME/fitness_coach/gc-final}"
if [ -z "$VIDEOS" ]; then
  if [ -z "${GC_BENCH_VIDEO:-}${GC_BENCH_VIDEOS:-}" ]; then
    ENV_FILE="${GC_BENCH_ENV:-$DEPLOY_ROOT/private/bench.env}"
    # shellcheck disable=SC1090
    [ -f "$ENV_FILE" ] && . "$ENV_FILE"
  fi
  if [ -n "${GC_BENCH_VIDEO:-}" ]; then
    VIDEOS="${GC_BENCH_LABEL:+$GC_BENCH_LABEL=}$GC_BENCH_VIDEO"
  else
    VIDEOS="${GC_BENCH_VIDEOS:-}"
  fi
fi
if [ -z "$VIDEOS" ] && [ "$DRY" = 0 ]; then
  echo "pi_bench: no video: pass --videos (label=path,...) or set GC_BENCH_VIDEO / GC_BENCH_VIDEOS" >&2
  exit 2
fi

if [ -n "${GC_PYTHON:-}" ]; then PY="$GC_PYTHON"
elif [ -x .venv/bin/python ]; then PY=".venv/bin/python"
elif [ -x ../.venv/bin/python ]; then
  PY="../.venv/bin/python"
  ROOT_ABS="$(cd .. && pwd)"
  export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$ROOT_ABS/.cache}" \
    XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$ROOT_ABS/.config}" \
    MPLCONFIGDIR="${MPLCONFIGDIR:-$ROOT_ABS/.config/matplotlib}" \
    GC_MODEL_DIR="${GC_MODEL_DIR:-$ROOT_ABS/models}"
elif command -v uv >/dev/null 2>&1; then
  PY="$(uv run --no-sync python -c 'import sys; print(sys.executable)')" || exit 2
else PY="python3"; fi
VIDEO_DIR="${GC_VIDEO_DIR:-}"
RUNS="${GC_RUNS_DIR:-runs}"
EX_DIR="${GC_EXERCISES_DIR:-src/groundedcoach/exercises}"
HAVE_TASKSET=0; command -v taskset >/dev/null 2>&1 && HAVE_TASKSET=1

# backend_env <後端規格>：印 env 指派（給 env 指令用）
backend_env() {
  local b="$1" name size
  [ -z "$b" ] && return 0
  name="${b%%:*}"; size=""; [ "$name" != "$b" ] && size="${b#*:}"
  printf 'GC_POSE_MODEL= GC_POSE_BACKEND=%s' "$name"
  case "$name" in
    mediapipe) [ -n "$size" ] && printf ' GC_MEDIAPIPE_MODEL=%s' "$size" ;;
    movenet) [ -n "$size" ] && printf ' GC_MOVENET_VARIANT=%s' "$size" ;;
  esac
  return 0
}
cores_env() { [ -n "$1" ] && printf 'GC_ORT_THREADS=%s' "$1"; return 0; }
cores_prefix() {
  if [ -n "$1" ] && [ "$HAVE_TASKSET" = 1 ]; then printf 'taskset -c 0-%s' "$(( $1 - 1 ))"; fi
  return 0
}

IFS=',' read -r -a LIST <<< "$VIDEOS"
# `代稱=路徑`：代稱只能是英數與 _ . -（不含 /），否則整項當路徑
has_label() { [[ "$1" =~ ^[A-Za-z0-9_.-]+= ]]; }
label_of() { if has_label "$1"; then echo "${1%%=*}"; else basename "$1"; fi; }
path_of() { if has_label "$1"; then echo "${1#*=}"; else echo "$1"; fi; }

# 連跑的部署根（run/ 底下有後端的 pid 與 port）：明寫的 GC_DEPLOY_ROOT → 部署版面（上一層有
# .venv 或 run/）的上一層 → 預設。不看 PY 走哪一支（GC_PYTHON 設了也一樣找本根的後端）。
if [ -n "${GC_DEPLOY_ROOT:-}" ]; then SOAK_ROOT="$GC_DEPLOY_ROOT"
elif [ -x ../.venv/bin/python ] || [ -d ../run ]; then SOAK_ROOT="$(cd .. && pwd)"
else SOAK_ROOT="$DEPLOY_ROOT"; fi
soak_url() {
  local port=""
  [ -f "$SOAK_ROOT/run/gc-backend.state" ] && port="$(sed -n 's/^port=//p' "$SOAK_ROOT/run/gc-backend.state" | head -n 1)"
  printf '%s' "${GC_SOAK_URL:-http://127.0.0.1:${port:-${GC_API_PORT:-8080}}}"
}

if [ "$DRY" = 1 ] && [ -n "$SOAK_MIN" ]; then
  echo "# dry-run：只印指令（連跑）"
  echo "$PY -m groundedcoach.eval.pi_probe soak --url $(soak_url) --video <$(label_of "${VIDEOS%%,*}")> --exercise <動作> --minutes $SOAK_MIN --interval ${GC_SOAK_INTERVAL:-30} --pid <run/gc-backend.pid>"
  echo "→ $RUNS/pi_bench/<ts>.soak.csv、<ts>.soak_jobs.csv、<ts>.soak.vcgencmd.txt"
  exit 0
fi
if [ "$DRY" = 1 ]; then
  echo "# dry-run：只印指令"
  echo "$PY -m groundedcoach.eval.pi_probe temp   # 前後各一次（無 vcgencmd 印 TBD）"
  echo "$PY -m groundedcoach.eval.pi_probe throttled   # 跑前也讀；raw 輸出附加到 <ts>.vcgencmd.txt"
  [ ${#LIST[@]} -eq 0 ] && LIST=("<video>")
  for v in "${LIST[@]}"; do
    for b in "${BACKEND_LIST[@]}"; do
      for c in "${CORE_LIST[@]}"; do
        pre="$(backend_env "$b") $(cores_env "$c") $(cores_prefix "$c")"
        pre="$(echo "$pre" | tr -s ' ' | sed 's/^ //')"
        echo "${pre:+env $pre }$PY -m groundedcoach.eval.pi_probe exec --stats <stats.json> -- $PY -m groundedcoach.cli analyze <$(label_of "$v")> --exercise <動作> --max-fps $MAXFPS --print-ort-config"
      done
    done
  done
  echo "→ $RUNS/pi_bench/<ts>.csv"
  exit 0
fi

[ "$HAVE_TASKSET" = 0 ] && [ -n "$CORES" ] && echo "pi_bench: 沒有 taskset，--cores 只設 GC_ORT_THREADS、不限制核心" >&2

OUT_DIR="$RUNS/pi_bench"; mkdir -p "$OUT_DIR" || exit 1
TS="$(date +%Y%m%dT%H%M%S)"

# guess_exercise <相對路徑>：--exercise → 上一層資料夾名 → 檔名第一個 _ 前的字 → squat
guess_exercise() {
  local d f
  if [ -n "$EXERCISE" ]; then echo "$EXERCISE"; return 0; fi
  d="$(basename "$(dirname "$1")")"
  f="$(basename "$1")"; f="${f%%_*}"
  if [ -f "$EX_DIR/$d/rules.json" ]; then echo "$d"
  elif [ -f "$EX_DIR/$f/rules.json" ]; then echo "$f"
  else echo "squat"; echo "pi_bench: 推不出動作，用 squat（只量 FPS）" >&2; fi
}
video_path() {
  local rel; rel="$(path_of "$1")"
  case "$rel" in /*) ;; *) [ -n "$VIDEO_DIR" ] && rel="$VIDEO_DIR/$rel" ;; esac
  printf '%s' "$rel"
}

if [ -n "$SOAK_MIN" ]; then
  v="${LIST[0]}"; label="$(label_of "$v")"; path="$(video_path "$v")"
  [ ${#LIST[@]} -gt 1 ] && echo "pi_bench: 連跑只用第一支影片（代稱 ${label}）" >&2
  [ -f "$path" ] || { echo "pi_bench: 找不到影片（代稱 ${label}）" >&2; exit 2; }
  VINFO="$OUT_DIR/$TS.videos.txt"
  $PY -m groundedcoach.eval.pi_probe video-info "$path" --label "$label" > "$VINFO" || exit 1
  ex="$(guess_exercise "$(path_of "$v")")"
  pid=""; [ -f "$SOAK_ROOT/run/gc-backend.pid" ] && pid="$(head -n 1 "$SOAK_ROOT/run/gc-backend.pid")"
  case "$pid" in ''|*[!0-9]*) pid=""; echo "pi_bench: 找不到後端 pid（${SOAK_ROOT##*/}/run/gc-backend.pid），CPU／記憶體寫 TBD" >&2 ;; esac
  echo "soak: video=$label exercise=$ex minutes=$SOAK_MIN interval=${GC_SOAK_INTERVAL:-30} url=$(soak_url)"
  $PY -m groundedcoach.eval.pi_probe soak --url "$(soak_url)" --video "$path" --exercise "$ex" \
    --minutes "$SOAK_MIN" --interval "${GC_SOAK_INTERVAL:-30}" ${pid:+--pid "$pid"} \
    --samples "$OUT_DIR/$TS.soak.csv" --jobs "$OUT_DIR/$TS.soak_jobs.csv" \
    --raw "$OUT_DIR/$TS.soak.vcgencmd.txt"
  rc=$?
  echo "samples: $OUT_DIR/$TS.soak.csv"
  echo "jobs: $OUT_DIR/$TS.soak_jobs.csv"
  echo "vcgencmd raw: $OUT_DIR/$TS.soak.vcgencmd.txt"
  echo "videos: $VINFO"
  exit "$rc"
fi
OUT="$OUT_DIR/$TS.csv"; RAW="$OUT_DIR/$TS.vcgencmd.txt"; VINFO="$OUT_DIR/$TS.videos.txt"
PROCLOG="$OUT_DIR/$TS.proc.jsonl"; STATS="$OUT_DIR/$TS.stats.tmp.json"
: > "$RAW"; : > "$VINFO"; : > "$PROCLOG"
$PY -m groundedcoach.eval.pi_probe header > "$OUT" || exit 1

COOLDOWN="${GC_BENCH_COOLDOWN:-0}"
case "$COOLDOWN" in ''|*[!0-9]*) echo "pi_bench: GC_BENCH_COOLDOWN 要非負整數秒" >&2; exit 2 ;; esac
NRUN=0
for v in "${LIST[@]}"; do
  label="$(label_of "$v")"
  path="$(video_path "$v")"
  [ -f "$path" ] || { echo "pi_bench: 找不到影片（代稱 ${label}）" >&2; exit 2; }
  $PY -m groundedcoach.eval.pi_probe video-info "$path" --label "$label" >> "$VINFO" || exit 1
  ex="$(guess_exercise "$(path_of "$v")")"

  for b in "${BACKEND_LIST[@]}"; do
    for c in "${CORE_LIST[@]}"; do
      # shellcheck disable=SC2046
      set -- $(backend_env "$b") $(cores_env "$c")
      envs=("$@")
      read -r -a pre <<< "$(cores_prefix "$c")"
      [ "$NRUN" -gt 0 ] && [ "$COOLDOWN" -gt 0 ] && sleep "$COOLDOWN"
      NRUN=$((NRUN + 1))
      t0="$($PY -m groundedcoach.eval.pi_probe temp)"
      th0="$($PY -m groundedcoach.eval.pi_probe throttled)"
      r_t0="$($PY -m groundedcoach.eval.pi_probe raw temp)"
      r_th0="$($PY -m groundedcoach.eval.pi_probe raw throttled)"
      load0="$(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null || echo TBD)"
      out="$(env ${envs[@]+"${envs[@]}"} $PY -m groundedcoach.eval.pi_probe exec --stats "$STATS" -- \
        ${pre[@]+"${pre[@]}"} $PY -m groundedcoach.cli analyze "$path" --exercise "$ex" \
        --max-fps "$MAXFPS" --print-ort-config)" \
        || { echo "pi_bench: analyze 失敗（代稱 ${label}，後端 ${b:-設定值}，核心 ${c:-不限}）" >&2
             echo "$out" >&2; rm -f "$STATS"; exit 1; }
      t1="$($PY -m groundedcoach.eval.pi_probe temp)"
      th="$($PY -m groundedcoach.eval.pi_probe throttled)"
      r_t1="$($PY -m groundedcoach.eval.pi_probe raw temp)"
      r_th1="$($PY -m groundedcoach.eval.pi_probe raw throttled)"
      {
        echo "== $label backend=${b:-setting} cores=${c:-all}"
        echo "before measure_temp: $r_t0"; echo "before get_throttled: $r_th0"
        echo "after measure_temp: $r_t1"; echo "after get_throttled: $r_th1"
      } >> "$RAW"
      session="$(printf '%s\n' "$out" | sed -n 's/^json: //p' | head -1)"
      reps="$($PY -c 'import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["summary"]["reps_counted"])' "$session" 2>/dev/null)" \
        || reps="TBD"
      echo "$out" | grep '^ort:' >&2
      row="$($PY -m groundedcoach.eval.pi_probe row --video "$label" --session "$session" \
        --temp-before "$t0" --temp-after "$t1" --throttled "$th" --spinning 0 --stats "$STATS")" \
        || exit 1
      echo "$row" >> "$OUT"
      $PY -c 'import json, sys
keys = ("video", "backend", "cores", "loadavg_before", "throttled_before", "reps")
rec = dict(zip(keys, sys.argv[1:7]))
with open(sys.argv[7], encoding="utf-8") as fh:
    rec["stats"] = json.load(fh)
print(json.dumps(rec))' "$label" "${b:-setting}" "${c:-all}" "$load0" "$th0" "$reps" "$STATS" >> "$PROCLOG" || exit 1
      rm -f "$STATS"
      # 一列摘要（重跑核對用）：欄位名＝值
      $PY - "$row" "$reps" <<'PYEOF'
import csv, sys
from groundedcoach.eval.pi_probe import BENCH_FIELDS
vals = dict(zip(BENCH_FIELDS, next(csv.reader([sys.argv[1]]))))
keys = ("video", "backend", "variant", "threads", "e2e_fps", "pose_ms_p50", "pose_ms_p95",
        "cpu_pct", "rss_mb", "temp_before", "temp_after", "throttled")
print("run: " + " ".join(f"{k}={vals.get(k, 'TBD')}" for k in keys) + f" reps={sys.argv[2]}")
PYEOF
    done
  done
done
echo "csv: $OUT"
echo "vcgencmd raw: $RAW"
echo "videos: $VINFO"
cat "$OUT"
