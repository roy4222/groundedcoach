#!/usr/bin/env bash
# X4c step 1 (ROY-668): pure pose-inference matrix on THIS host. Run it on the Pi from app/:
#   ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/app && bash experiments/X4c_pi_pose/infer/run_all.sh'
#   bash experiments/X4c_pi_pose/infer/run_all.sh --dry-run     # print the plan only
#
# Venv: its own measurement venv at $GC_DEPLOY_ROOT/.bench-venv (pip: mediapipe==1.3.0,
# onnxruntime==1.32.0, opencv-python-headless==5.1.0.* = the versions in RESULT.md);
# never the product venv.
# Videos: GC_BENCH_VIDEOS="label=path,label=path", else the private env file $GC_BENCH_ENV
# (default $GC_DEPLOY_ROOT/private/bench.env, not in the repo). Only labels + sha256 are written.
# Matrix: required {mediapipe heavy, full; movenet thunder} x reference {mediapipe lite;
# movenet lightning} x threads {2,4} x every video, 30 warm-up + 300 timed frames; then a
# whole-clip sanity pass (4 threads) of all five models on the first video.
# Each run has its own timeout (GC_BENCH_TIMEOUT, default 300 s) and ends with the run.
# Knobs: GC_BENCH_FRAMES / _WARMUP / _TIMEOUT / _COOLDOWN / _SANITY (defaults 300/30/300/15/1).
# Output: experiments/X4c_pi_pose/infer/raw/<date>.csv, .vcgencmd.txt, .env.txt, .log
# (+ .stderr.txt with library logs, git-ignored)
# Exit: 0 every required row has status=ok; 1 a required row is error/short/timed out (the row
# says why; bench_infer.py exits non-zero for those); 2 setup.
set -u
cd "$(dirname "$0")/../../.." || exit 2

ROOT="${GC_DEPLOY_ROOT:-$HOME/fitness_coach/gc-final}"
case "$ROOT" in
  "$HOME"/fitness_coach/*) ;;
  *) echo "run_all: refuse: GC_DEPLOY_ROOT must be under ~/fitness_coach" >&2; exit 2 ;;
esac
DRY=0
case "${1:-}" in
  --dry-run) DRY=1 ;;
  "") ;;
  *) echo "run_all: unknown argument $1" >&2; exit 2 ;;
esac

VENV="$ROOT/.bench-venv"
PY="$VENV/bin/python"
BENCH="experiments/X4c_pi_pose/infer/bench_infer.py"
RAW_DIR="experiments/X4c_pi_pose/infer/raw"
ENV_FILE="${GC_BENCH_ENV:-$ROOT/private/bench.env}"
if [ -z "${GC_BENCH_VIDEOS:-}" ] && [ -f "$ENV_FILE" ]; then
  # shellcheck disable=SC1090
  . "$ENV_FILE"
fi
VIDEOS="${GC_BENCH_VIDEOS:-}"
if [ -z "$VIDEOS" ] && [ -n "${GC_BENCH_VIDEO:-}" ]; then
  VIDEOS="${GC_BENCH_LABEL:-unlabeled}=$GC_BENCH_VIDEO"
fi
[ -n "$VIDEOS" ] || { echo "run_all: no videos (set GC_BENCH_VIDEOS or $ENV_FILE)" >&2; exit 2; }

FRAMES="${GC_BENCH_FRAMES:-300}"
WARMUP="${GC_BENCH_WARMUP:-30}"
TIMEOUT="${GC_BENCH_TIMEOUT:-300}"
COOLDOWN="${GC_BENCH_COOLDOWN:-15}"
SANITY="${GC_BENCH_SANITY:-1}"  # 0 = skip the whole-clip sanity pass (quick checks only)
# host column label: never the real hostname (bench_infer.py falls back to <os>-<arch>)
case "$(tr -d '\0' < /proc/device-tree/model 2>/dev/null)" in
  "Raspberry Pi 5"*) export GC_BENCH_HOST="${GC_BENCH_HOST:-pi5}" ;;
esac
REQUIRED="mediapipe:heavy mediapipe:full movenet:thunder"
REFERENCE="mediapipe:lite movenet:lightning"
THREADS="2 4"

IFS=',' read -r -a VLIST <<< "$VIDEOS"
plan() {  # role backend:variant threads label frames warmup
  for entry in "${VLIST[@]}"; do
    label="${entry%%=*}"
    for t in $THREADS; do
      for spec in $REQUIRED; do echo "required $spec $t $label $FRAMES $WARMUP"; done
      for spec in $REFERENCE; do echo "reference $spec $t $label $FRAMES $WARMUP"; done
    done
  done
  [ "$SANITY" = 1 ] || return 0
  first="${VLIST[0]%%=*}"
  for spec in $REQUIRED $REFERENCE; do echo "sanity $spec 4 $first 0 0"; done
}

if [ "$DRY" = 1 ]; then
  echo "# dry-run: venv=$VENV timeout=${TIMEOUT}s cooldown=${COOLDOWN}s"
  plan | while read -r role spec t label frames warmup; do
    echo "timeout $TIMEOUT $PY $BENCH --backend ${spec%%:*} --variant ${spec#*:}" \
      "--threads $t --video <$label> --label $label --frames $frames --warmup $warmup --role $role"
  done
  echo "-> $RAW_DIR/<date>.csv"
  exit 0
fi

# ---- measurement venv (own, not the product one) ----
if [ ! -x "$PY" ]; then
  python3 -m venv "$VENV" || { echo "run_all: venv create failed" >&2; exit 2; }
fi
"$PY" -m pip install -q --disable-pip-version-check \
  "mediapipe==1.3.0" "onnxruntime==1.32.0" "opencv-python-headless==5.1.0.*" \
  || { echo "run_all: pip install failed" >&2; exit 2; }

mkdir -p "$RAW_DIR" || exit 2
STAMP="$(date +%F)"
[ -e "$RAW_DIR/$STAMP.csv" ] && STAMP="$(date +%F_%H%M%S)"
CSV="$RAW_DIR/$STAMP.csv"
VC="$RAW_DIR/$STAMP.vcgencmd.txt"
ENVTXT="$RAW_DIR/$STAMP.env.txt"
LOG="$RAW_DIR/$STAMP.log"
ERR="$RAW_DIR/$STAMP.stderr.txt"  # MediaPipe/LiteRT chatter; not committed
: > "$CSV"  # bench_infer.py writes the header into an empty file
: > "$VC"
: > "$LOG"
: > "$ERR"

{
  echo "date_utc: $(date -u +%FT%TZ)"
  echo "commit: ${GC_COMMIT:-$(cat .gc_commit 2>/dev/null || git rev-parse --short=12 HEAD 2>/dev/null || echo unknown)}"
  echo "uname: $(uname -srm)"
  echo "board: $(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"
  # shellcheck disable=SC1091
  echo "os: $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME")"
  echo "nproc: $(nproc 2>/dev/null)"
  echo "mem_total: $(awk '/MemTotal/ {print $2 " kB"}' /proc/meminfo 2>/dev/null)"
  echo "python (bench venv): $("$PY" --version 2>&1)"
  echo "pip freeze (bench venv, selected):"
  "$PY" -m pip freeze --disable-pip-version-check 2>/dev/null \
    | grep -i -E '^(mediapipe|onnxruntime|opencv-python-headless|opencv-contrib-python|numpy)==' \
    | sed -E 's/^(opencv-[a-z-]+==[0-9]+[.][0-9]+[.][0-9]+)[.][0-9]+$/\1.x/'
  echo "(opencv build number masked: the full string collides with the public-scan denylist)"
  echo "cv2 provided by: $("$PY" -c 'import importlib.metadata as m; print(m.packages_distributions().get("cv2"))' 2>&1)"
  echo "vcgencmd version: $(vcgencmd version 2>/dev/null | head -1 | sed 's/[[:space:]]*$//' || echo TBD)"
  echo "load before: $(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null)"
} > "$ENVTXT"

path_of() {  # label -> path
  local e
  for e in "${VLIST[@]}"; do
    [ "${e%%=*}" = "$1" ] && { echo "${e#*=}"; return; }
  done
}

FAILED=0
N=0
while read -r role spec t label frames warmup; do
  backend="${spec%%:*}"
  variant="${spec#*:}"
  [ "$N" -gt 0 ] && sleep "$COOLDOWN"
  N=$((N + 1))
  before="$(wc -l < "$CSV")"
  echo "== run $N: $role $spec threads=$t video=$label frames=$frames" | tee -a "$LOG"
  timeout "$TIMEOUT" "$PY" "$BENCH" --backend "$backend" --variant "$variant" --threads "$t" \
    --video "$(path_of "$label")" --label "$label" --frames "$frames" --warmup "$warmup" \
    --role "$role" --out "$CSV" --vcgencmd-log "$VC" >> "$LOG" 2>> "$ERR"
  rc=$?
  after="$(wc -l < "$CSV")"
  if [ "$rc" != 0 ] && [ "$after" = "$before" ]; then
    reason="exit $rc"
    [ "$rc" = 124 ] && reason="timeout after ${TIMEOUT} s"
    "$PY" "$BENCH" --backend "$backend" --variant "$variant" --threads "$t" --label "$label" \
      --frames "$frames" --warmup "$warmup" --role "$role" --out "$CSV" \
      --fail "$reason" >> "$LOG" 2>> "$ERR"
  fi
  tail -n 1 "$LOG"
  [ "$rc" != 0 ] && [ "$role" = required ] && FAILED=1
done < <(plan)

echo "load after: $(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null)" >> "$ENVTXT"
echo "csv: $CSV"
echo "vcgencmd raw: $VC"
echo "env: $ENVTXT"
[ "$FAILED" = 0 ] && echo "run_all: OK" || echo "run_all: some required rows failed (see csv status/note)"
exit "$FAILED"
