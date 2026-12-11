#!/usr/bin/env bash
# X4c step 2 (ROY-668): product pipeline on THIS host — upload-path table and live-load table.
# Run it on the Pi from the deployed app/ (product venv = ../.venv, made by deploy/pi/push.sh):
#   ssh $GC_PI_SSH 'cd <deploy root>/app && bash experiments/X4c_pi_pose/e2e/run_e2e.sh'
#   bash experiments/X4c_pi_pose/e2e/run_e2e.sh --dry-run      # print the plan only
#
# Upload path: scripts/pi_bench.sh over every video x model x core count (`gc analyze`, every
#   frame, --max-fps 30 = no change for clips <= 30 fps).
# Live load: live_load.py feeds the per-frame core at GC_LIVE_FPS (default 15) for GC_LIVE_SECONDS
#   (default 120) per video x model x core count, under `taskset -c 0-(N-1)`, GC_ORT_THREADS=N.
# Models: GC_MODEL_DIR (default <deploy root>/models) must hold mediapipe/pose_landmarker_*.task
#   and 115T/, 115L/ (not in the repo; RESULT.md says how they were laid out).
# Videos: GC_BENCH_VIDEOS="label=path,...", else the private env file $GC_BENCH_ENV
#   (default ~/fitness_coach/gc-final/private/bench.env). Only labels + sha256 are written.
# Knobs: GC_E2E_MODELS (default the five below), GC_E2E_CORES ("2,4"), GC_E2E_PARTS
#   ("upload,live"), GC_BENCH_COOLDOWN (15 s between runs), GC_LIVE_FPS, GC_LIVE_SECONDS,
#   GC_LIVE_TIMEOUT (seconds per live run, default GC_LIVE_SECONDS + 180).
# Output: experiments/X4c_pi_pose/e2e/raw/<stamp>.upload.csv (+ .upload.vcgencmd.txt,
#   .upload.proc.jsonl, .videos.txt), <stamp>.live.csv, <stamp>.env.txt, <stamp>.log
#   (+ <stamp>.stderr.txt with library logs, git-ignored; a failing run's message is there).
# Exit: 0 every run finished; 1 a run failed (the log says which); 2 setup.
set -u
cd "$(dirname "$0")/../../.." || exit 2

ROOT="$(cd .. && pwd)"
case "$ROOT" in
  "$HOME"/fitness_coach/*) ;;
  *) echo "run_e2e: refuse: the deploy root must be under ~/fitness_coach" >&2; exit 2 ;;
esac
DRY=0
case "${1:-}" in
  --dry-run) DRY=1 ;;
  "") ;;
  *) echo "run_e2e: unknown argument $1" >&2; exit 2 ;;
esac

PY="$ROOT/.venv/bin/python"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$ROOT/.cache}" XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$ROOT/.config}" \
  MPLCONFIGDIR="${MPLCONFIGDIR:-$ROOT/.config/matplotlib}" GC_ENV_FILE="${GC_ENV_FILE:-/nonexistent}"
export GC_MODEL_DIR="${GC_MODEL_DIR:-$ROOT/models}"
ENV_FILE="${GC_BENCH_ENV:-$HOME/fitness_coach/gc-final/private/bench.env}"
if [ -z "${GC_BENCH_VIDEOS:-}${GC_BENCH_VIDEO:-}" ] && [ -f "$ENV_FILE" ]; then
  # shellcheck disable=SC1090
  . "$ENV_FILE"
fi
VIDEOS="${GC_BENCH_VIDEOS:-}"
if [ -z "$VIDEOS" ] && [ -n "${GC_BENCH_VIDEO:-}" ]; then
  VIDEOS="${GC_BENCH_LABEL:+$GC_BENCH_LABEL=}$GC_BENCH_VIDEO"
fi
[ -n "$VIDEOS" ] || { echo "run_e2e: no videos (set GC_BENCH_VIDEOS / GC_BENCH_VIDEO or $ENV_FILE)" >&2; exit 2; }
MODELS="${GC_E2E_MODELS:-mediapipe:heavy,mediapipe:full,movenet:thunder,mediapipe:lite,movenet:lightning}"
CORES="${GC_E2E_CORES:-2,4}"
PARTS="${GC_E2E_PARTS:-upload,live}"
export GC_BENCH_COOLDOWN="${GC_BENCH_COOLDOWN:-15}"
LIVE_FPS="${GC_LIVE_FPS:-15}"
LIVE_SECONDS="${GC_LIVE_SECONDS:-120}"
LIVE_TIMEOUT="${GC_LIVE_TIMEOUT:-$((${LIVE_SECONDS%.*} + 180))}"
RAW_DIR="experiments/X4c_pi_pose/e2e/raw"
# host label: never the real hostname
case "$(tr -d '\0' < /proc/device-tree/model 2>/dev/null)" in
  "Raspberry Pi 5"*) export GC_BENCH_HOST="${GC_BENCH_HOST:-pi5}" ;;
esac

IFS=',' read -r -a VLIST <<< "$VIDEOS"
IFS=',' read -r -a MLIST <<< "$MODELS"
IFS=',' read -r -a CLIST <<< "$CORES"
backend_env() {  # backend[:variant] -> env assignments (same as pi_bench.sh)
  local name="${1%%:*}" size=""
  [ "$name" != "$1" ] && size="${1#*:}"
  printf 'GC_POSE_MODEL= GC_POSE_BACKEND=%s' "$name"
  case "$name" in
    mediapipe) [ -n "$size" ] && printf ' GC_MEDIAPIPE_MODEL=%s' "$size" ;;
    movenet) [ -n "$size" ] && printf ' GC_MOVENET_VARIANT=%s' "$size" ;;
  esac
  return 0
}
# `alias=path` entries, parsed as in pi_bench.sh: the alias is [A-Za-z0-9_.-]+ (no /), else the
# whole entry is a path and the alias is its file name; relative paths are under GC_VIDEO_DIR.
has_label() { [[ "$1" =~ ^[A-Za-z0-9_.-]+= ]]; }
label_of() { if has_label "$1"; then echo "${1%%=*}"; else basename "$1"; fi; }
path_of() {
  local p="$1"
  has_label "$1" && p="${1#*=}"
  case "$p" in /*) ;; *) [ -n "${GC_VIDEO_DIR:-}" ] && p="$GC_VIDEO_DIR/$p" ;; esac
  echo "$p"
}

if [ "$DRY" = 1 ]; then
  echo "# dry-run: python=$PY models=$GC_MODEL_DIR parts=$PARTS cooldown=${GC_BENCH_COOLDOWN}s"
  case ",$PARTS," in *,upload,*)
    echo "bash scripts/pi_bench.sh --videos <${#VLIST[@]} videos> --exercise bicep_curl --backends $MODELS --cores $CORES" ;;
  esac
  case ",$PARTS," in *,live,*)
    for entry in "${VLIST[@]}"; do for m in "${MLIST[@]}"; do for c in "${CLIST[@]}"; do
      echo "timeout $LIVE_TIMEOUT env $(backend_env "$m") GC_ORT_THREADS=$c taskset -c 0-$((c - 1))" \
        "$PY experiments/X4c_pi_pose/e2e/live_load.py --video <$(label_of "$entry")> --label $(label_of "$entry")" \
        "--fps $LIVE_FPS --seconds $LIVE_SECONDS"
    done; done; done ;;
  esac
  echo "-> $RAW_DIR/<stamp>.*"
  exit 0
fi

[ -x "$PY" ] || { echo "run_e2e: no product venv at <deploy root>/.venv (run deploy/pi/push.sh)" >&2; exit 2; }
command -v taskset >/dev/null 2>&1 || { echo "run_e2e: taskset not found" >&2; exit 2; }
mkdir -p "$RAW_DIR" || exit 2
STAMP="$(date +%F_%H%M%S)"
ENVTXT="$RAW_DIR/$STAMP.env.txt"
LOG="$RAW_DIR/$STAMP.log"
ERR="$RAW_DIR/$STAMP.stderr.txt"  # MediaPipe/LiteRT chatter; git-ignored
: > "$LOG"; : > "$ERR"
log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$LOG"; }
tilde() { sed "s|$HOME|~|g"; }  # the log is committed: no home path (it carries the account name)

{
  echo "date_utc: $(date -u +%FT%TZ)"
  echo "commit: $(cut -c1-12 .gc_commit 2>/dev/null || echo unknown)"
  echo "host: ${GC_BENCH_HOST:-$(uname -s | tr '[:upper:]' '[:lower:]')-$(uname -m)}"
  echo "uname: $(uname -srm)"
  echo "board: $(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"
  # shellcheck disable=SC1091
  echo "os: $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME")"
  echo "nproc: $(nproc 2>/dev/null)"
  echo "mem_total: $(awk '/MemTotal/ {print $2 " kB"}' /proc/meminfo 2>/dev/null)"
  echo "vcgencmd version: $(vcgencmd version 2>/dev/null | head -1 || echo TBD)"
  echo "loadavg_start: $(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null)"
  echo "python (product venv): $("$PY" --version 2>&1)"
  echo "packages (product venv; OpenCV build number masked, see RESULT.md):"
  "$PY" - <<'PYEOF'
import importlib.metadata as md
import re
for p in ("mediapipe", "onnxruntime", "opencv-python-headless", "opencv-contrib-python", "numpy"):
    try:
        v = md.version(p)
    except md.PackageNotFoundError:
        continue
    if p.startswith("opencv"):
        v = re.sub(r"^(\d+\.\d+\.\d+)\.\d+$", r"\1.x", v)
    print(f"  {p}=={v}")
PYEOF
  echo "models (GC_MODEL_DIR layout; sha256 first 16):"
  for f in mediapipe/pose_landmarker_heavy.task mediapipe/pose_landmarker_full.task \
           mediapipe/pose_landmarker_lite.task 115T/model_float32.onnx 115L/model_float32.onnx; do
    if [ -e "$GC_MODEL_DIR/$f" ]; then
      echo "  $f $(sha256sum "$GC_MODEL_DIR/$f" | cut -c1-16)"
    else
      echo "  $f MISSING"
    fi
  done
  echo "env: GC_BENCH_COOLDOWN=$GC_BENCH_COOLDOWN live_fps=$LIVE_FPS live_seconds=$LIVE_SECONDS cores=$CORES models=$MODELS"
} > "$ENVTXT"
log "env: $ENVTXT"

rc=0
case ",$PARTS," in *,upload,*)
  log "upload: start"
  TMPRUNS="$ROOT/.tmp/x4c-e2e-runs.$STAMP"
  mkdir -p "$TMPRUNS" || exit 2
  GC_RUNS_DIR="$TMPRUNS" GC_PYTHON="$PY" bash scripts/pi_bench.sh --videos "$VIDEOS" \
    --exercise bicep_curl --backends "$MODELS" --cores "$CORES" 2>> "$ERR" | tilde >> "$LOG"
  urc=${PIPESTATUS[0]}
  log "upload: pi_bench rc=$urc"
  [ "$urc" = 0 ] || rc=1
  for f in "$TMPRUNS"/pi_bench/*.csv; do [ -e "$f" ] && cp "$f" "$RAW_DIR/$STAMP.upload.csv"; done
  for ext in vcgencmd.txt proc.jsonl; do
    for f in "$TMPRUNS"/pi_bench/*."$ext"; do [ -e "$f" ] && cp "$f" "$RAW_DIR/$STAMP.upload.$ext"; done
  done
  for f in "$TMPRUNS"/pi_bench/*.videos.txt; do [ -e "$f" ] && cp "$f" "$RAW_DIR/$STAMP.videos.txt"; done
  ;;
esac

case ",$PARTS," in *,live,*)
  log "live: start fps=$LIVE_FPS seconds=$LIVE_SECONDS"
  first=1
  for entry in "${VLIST[@]}"; do
    label="$(label_of "$entry")"; path="$(path_of "$entry")"
    for m in "${MLIST[@]}"; do
      for c in "${CLIST[@]}"; do
        [ "$first" = 1 ] || sleep "$GC_BENCH_COOLDOWN"
        first=0
        # shellcheck disable=SC2046
        timeout "$LIVE_TIMEOUT" env $(backend_env "$m") GC_ORT_THREADS="$c" \
          taskset -c "0-$((c - 1))" \
          "$PY" experiments/X4c_pi_pose/e2e/live_load.py --video "$path" --label "$label" \
          --exercise bicep_curl --fps "$LIVE_FPS" --seconds "$LIVE_SECONDS" \
          --out "$RAW_DIR/$STAMP.live.csv" 2>> "$ERR" | tilde >> "$LOG"
        lrc=${PIPESTATUS[0]}
        log "live: $label $m cores=$c rc=$lrc"
        [ "$lrc" = 0 ] || rc=1
      done
    done
  done
  ;;
esac

log "run_e2e: done rc=$rc"
for f in "$RAW_DIR/$STAMP".*; do echo "$f"; done | tee -a "$LOG"
exit "$rc"
