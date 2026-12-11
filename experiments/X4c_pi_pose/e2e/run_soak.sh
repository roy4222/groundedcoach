#!/usr/bin/env bash
# X4c step 2 (ROY-668): the >= 10-minute soak (acceptance 7, third table). Run it on the Pi from
# the X4c deploy root (not the shared gc-final/app):
#   ssh $GC_PI_SSH 'cd ~/fitness_coach/gc-final/x4c-e2e/app && bash experiments/X4c_pi_pose/e2e/run_soak.sh'
#   bash experiments/X4c_pi_pose/e2e/run_soak.sh --dry-run
# 1. Starts its OWN backend from this deploy root (deploy/pi/start.sh, 127.0.0.1 only) on
#    GC_API_PORT (default 8081, so it never meets the shared backend on 8080). Refuses (exit 2) when
#    a backend of this root already runs, the port is busy or systemd manages the unit: it never
#    stops or restarts anything it did not start.
# 2. scripts/pi_bench.sh --soak-min GC_SOAK_MIN (default 10): uploads the bench video again and
#    again through the local API (upload to report), one at a time; every 30 s it records the
#    temperature, get_throttled and the backend's CPU / memory.
# 3. Stops only the backend it started (deploy/pi/stop.sh, by this root's pidfile), also on error.
# 4. Copies the outputs to e2e/raw/<stamp>.soak.* and prints each file with its sha256, so the
#    whole output can be pasted on the ticket and the files rebuilt byte for byte.
# The backend uses this root's settings: no env file -> GC_API_OPEN=1 and no OpenRouter key, so
#   the language-model stations use their fallback (the jobs CSV says which calls were stubs and
#   the report's meta.model). Uploads and reports stay in this root's runs/ and data/.
# Exit: the soak's exit code (0 = >= GC_SOAK_MIN minutes and every upload done, 1 = not);
#   2 setup or refused start; 1 also when stopping our backend failed.
set -u
cd "$(dirname "$0")/../../.." || exit 2
ROOT="$(cd .. && pwd)"
case "$ROOT" in
  "$HOME"/fitness_coach/*) ;;
  *) echo "run_soak: refuse: the deploy root must be under ~/fitness_coach" >&2; exit 2 ;;
esac
DRY=0
case "${1:-}" in
  --dry-run) DRY=1 ;;
  "") ;;
  *) echo "run_soak: unknown argument $1" >&2; exit 2 ;;
esac
export GC_DEPLOY_ROOT="$ROOT" GC_API_PORT="${GC_API_PORT:-8081}"
MIN="${GC_SOAK_MIN:-10}"
RAW_DIR="${GC_SOAK_RAW:-experiments/X4c_pi_pose/e2e/raw}"
if [ "$DRY" = 1 ]; then
  echo "# dry-run: print the plan only"
  echo "bash deploy/pi/status.sh   # must say not running (exit 3)"
  echo "bash deploy/pi/start.sh    # GC_DEPLOY_ROOT=<this root> GC_API_PORT=$GC_API_PORT"
  echo "bash scripts/pi_bench.sh --soak-min $MIN --exercise bicep_curl"
  echo "bash deploy/pi/stop.sh     # only the backend started above"
  echo "→ $RAW_DIR/<stamp>.soak.*"
  exit 0
fi

bash deploy/pi/status.sh >/dev/null 2>&1
st=$?
[ "$st" = 3 ] || { echo "run_soak: a backend of this root already runs (status rc=$st); not touching it" >&2; exit 2; }
STARTED=0
cleanup() {
  [ "$STARTED" = 1 ] || return 0
  STARTED=0
  bash deploy/pi/stop.sh || { echo "run_soak: stop.sh failed; our backend may still run" >&2; return 1; }
}
trap 'cleanup' EXIT
trap 'exit 1' HUP INT TERM
start_out="$(bash deploy/pi/start.sh 2>&1)"
src=$?
printf '%s\n' "${start_out//"$HOME"/\~}"
if [ "$src" != 0 ]; then
  # start.sh can fail after its backend is up (health timeout: "it is left running"). The status
  # was "not running" just before, so a backend of this root now is ours: stop it on the way out.
  bash deploy/pi/status.sh >/dev/null 2>&1
  case $? in 0 | 1) STARTED=1 ;; esac
  echo "run_soak: start.sh rc=$src; the soak did not run" >&2
  exit 2
fi
STARTED=1

TMP="$ROOT/.tmp/x4c-soak"   # pi_bench's own outputs, stdout and stderr (paths inside): not in the repo
mkdir -p "$RAW_DIR" "$TMP" || exit 2
STAMP="$(date +%Y-%m-%d_%H%M%S)"
GC_RUNS_DIR="$TMP" GC_BENCH_ENV="${GC_BENCH_ENV:-$HOME/fitness_coach/gc-final/private/bench.env}" \
  bash scripts/pi_bench.sh --soak-min "$MIN" --exercise bicep_curl \
  > "$TMP/$STAMP.stdout.txt" 2> "$TMP/$STAMP.stderr.txt"
rc=$?
cleanup || rc=1
grep '^soak: ' "$TMP/$STAMP.stdout.txt" | tee "$RAW_DIR/$STAMP.soak.log"
# this run's files only: pi_bench prints their paths (an older run's files stay in $TMP)
base="$(sed -n 's/^samples: //p' "$TMP/$STAMP.stdout.txt" | head -n 1)"
base="${base%.soak.csv}"
if [ -z "$base" ] || [ ! -f "$base.soak.csv" ]; then
  echo "run_soak: no soak output from this run (rc=$rc); stdout/stderr kept in <root>/.tmp/x4c-soak/" >&2
  exit 1
fi
cp "$base.soak.csv" "$RAW_DIR/$STAMP.soak.csv"
cp "$base.soak_jobs.csv" "$RAW_DIR/$STAMP.soak_jobs.csv"
cp "$base.soak.vcgencmd.txt" "$RAW_DIR/$STAMP.soak.vcgencmd.txt"
cp "$base.videos.txt" "$RAW_DIR/$STAMP.soak.videos.txt"
{
  echo "date_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "machine=$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || uname -m)"
  echo "os=$(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME")"
  echo "kernel=$(uname -r)"
  echo "python=$("$ROOT/.venv/bin/python" -c 'import platform; print(platform.python_version())' 2>/dev/null || echo TBD)"
  "$ROOT/.venv/bin/python" - <<'PYEOF' 2>/dev/null || echo "packages=TBD"
import importlib.metadata as m
for p in ("groundedcoach", "mediapipe", "onnxruntime", "opencv-python-headless", "numpy"):
    try:
        v = m.version(p)
    except m.PackageNotFoundError:
        v = "not installed"
    if p.startswith("opencv") and v.count(".") >= 3:  # build number masked, as in step 1
        v = ".".join(v.split(".")[:3]) + ".x"
    print(f"{p}={v}")
PYEOF
  echo "soak_min=$MIN interval=${GC_SOAK_INTERVAL:-30} port=$GC_API_PORT"
} > "$RAW_DIR/$STAMP.soak.env.txt"
for f in "$RAW_DIR/$STAMP".soak*; do
  echo "===== $(basename "$f") sha256=$(sha256sum "$f" | cut -d' ' -f1)"
  cat "$f"
done
echo "run_soak: done rc=$rc"
exit "$rc"
