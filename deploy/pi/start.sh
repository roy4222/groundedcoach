#!/usr/bin/env bash
# Start the backend on THIS host in the background, listening on 127.0.0.1 only.
#   bash deploy/pi/start.sh               start, wait for GET /api/health = 200, "started pid=<n>"
#   bash deploy/pi/start.sh --foreground  run in the foreground (the systemd unit, or inside tmux)
# The process survives the SSH session: nohup plus its own session (setsid). Its pid, start time and
# port go to $GC_DEPLOY_ROOT/run/ (also with --foreground: exec keeps the pid); stop.sh and
# status.sh read them. One start.sh at a time per root (run/start.lock).
# Env: GC_DEPLOY_ROOT; GC_API_PORT (default 8080; the backend reads it); GC_ENV_FILE (default
#   $GC_DEPLOY_ROOT/env/gc.env, made absolute here; the backend loads it, this script only checks
#   that it exists and never reads it); GC_API_KEYS; GC_START_TIMEOUT (whole seconds to wait for
#   health, default 60); GC_SYSTEMD_UNIT (default gc-backend.service); GC_BACKEND_MODULE (default
#   groundedcoach.api); GC_POSE_CHECK (0 skips the pose model check).
# Pose model check: builds the configured pose backend once before starting. Missing model with
#   GC_API_RUNNER=orchestrator -> exit 1 and the scripts/fetch_pose_models.sh command to run; with
#   the fixture runner (default) a warning only. Never falls back to another backend.
# Exported unless already set: GC_RUNS_DIR=$ROOT/runs, GC_DATA_DIR=$ROOT/data,
#   GC_MODEL_DIR=$ROOT/models, GC_COMMIT=<app/.gc_commit>, GC_ENV_FILE. The process environment wins
#   over the env file (load_dotenv override=False), so set these here, not in gc.env.
# Guard switch: no env file and no GC_API_KEYS -> exports GC_API_OPEN=1 and prints
#   "api open: no env file" (the backend refuses to start without a guard module otherwise).
# Exit: 0 started, or already running; 1 failed (port taken, not installed, died, no health,
#   another start.sh is running); 2 refused root or bad usage (also a bad GC_START_TIMEOUT);
#   3 the systemd unit is active ("managed by systemd").
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$(cd "$HERE/../.." && pwd)"
# shellcheck source=deploy/pi/lib.sh
. "$HERE/lib.sh"

FG=0
for a in "$@"; do
  case "$a" in
    --foreground) FG=1 ;;
    -h | --help)
      awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "$0"
      exit 0
      ;;
    *)
      echo "start: unknown argument $a" >&2
      exit 2
      ;;
  esac
done

ROOT="$(gc_resolve_root "${GC_DEPLOY_ROOT:-}")" || exit 2
gc_keep_writes_inside "$ROOT"
gc_backend_paths "$ROOT"
PORT="${GC_API_PORT:-8080}"
PY="$ROOT/.venv/bin/python"
URL="http://127.0.0.1:$PORT"
WAIT="$(gc_seconds GC_START_TIMEOUT "${GC_START_TIMEOUT:-60}")" || exit 2

if [ "$FG" = 0 ] && gc_systemd_active "$UNIT"; then
  echo "start: managed by systemd ($UNIT is active); use systemctl to restart it" >&2
  exit 3
fi
mkdir -p "$RUN_DIR" || exit 1
gc_start_lock || exit 1
trap gc_start_unlock EXIT
trap 'exit 1' HUP INT TERM
if [ -f "$PIDFILE" ]; then
  old="$(head -n 1 "$PIDFILE")"
  gc_backend_check "$old" "$MODULE" "$(gc_state started)"
  case $? in
    0)
      echo "start: already running pid=$old url=http://127.0.0.1:$(gc_state port)"
      [ "$FG" = 0 ] && exit 0
      echo "start: --foreground cannot attach to it; stop it first" >&2
      exit 1
      ;;
    2) echo "start: warning: pid $old in the pidfile is another program now; ignoring it" >&2 ;;
  esac
fi
[ -x "$PY" ] || {
  gc_tilde "start: not installed: $PY missing (run deploy/pi/push.sh first)" >&2
  exit 1
}
if gc_port_busy "$PORT"; then
  echo "start: port $PORT on 127.0.0.1 is already in use; stop that first or set GC_API_PORT" >&2
  exit 1
fi

# The backend loads GC_ENV_FILE after the cd below and does not expand ~, so make it absolute
# here (relative to where start.sh was called): the check and the backend then see the same file.
GC_ENV_FILE="${GC_ENV_FILE:-$ROOT/env/gc.env}"
# shellcheck disable=SC2088 # matching a literal ~ on purpose
case "$GC_ENV_FILE" in
  "~/"*) GC_ENV_FILE="$HOME/${GC_ENV_FILE#"~/"}" ;;
  /*) ;;
  *) GC_ENV_FILE="$PWD/$GC_ENV_FILE" ;;
esac
export GC_ENV_FILE
export GC_RUNS_DIR="${GC_RUNS_DIR:-$ROOT/runs}" GC_DATA_DIR="${GC_DATA_DIR:-$ROOT/data}"
export GC_MODEL_DIR="${GC_MODEL_DIR:-$ROOT/models}" GC_API_PORT="$PORT"
if [ -z "${GC_COMMIT:-}" ] && [ -f "$APP/.gc_commit" ]; then
  GC_COMMIT="$(head -n 1 "$APP/.gc_commit")"
  export GC_COMMIT
fi
if [ ! -e "$GC_ENV_FILE" ] && [ -z "${GC_API_KEYS:-}" ]; then
  export GC_API_OPEN=1
  echo "api open: no env file"
fi
mkdir -p "$GC_RUNS_DIR" "$GC_DATA_DIR" "$TMPDIR" || exit 1
cd "$APP" || exit 1
# Pose model (ROY-668): fail here, with the fetch command, not on the first upload.
gc_pose_check "$PY" "$ROOT" || {
  echo "start: FAIL: the pose backend cannot be built; nothing started" >&2
  exit 1
}

# record <pid>: the pidfile and the state file stop.sh and status.sh check against.
record() {
  printf '%s\n' "$1" >"$PIDFILE"
  printf 'port=%s\nstarted=%s\nsince=%s\nmodule=%s\ncommit=%s\n' "$PORT" "$(gc_proc_started "$1")" \
    "$(gc_proc_since "$1")" "$MODULE" "${GC_COMMIT:-unknown}" >"$STATEFILE"
}

if [ "$FG" = 1 ]; then
  record "$$" # exec below keeps this pid and its start identity
  gc_start_unlock
  trap - EXIT HUP INT TERM
  exec "$PY" -m "$MODULE"
fi

echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) start commit=${GC_COMMIT:-unknown} port=$PORT" >>"$LOGFILE"
FIRST_LINE="$(wc -l <"$LOGFILE" | tr -d ' ')" # this start's lines begin here
# setsid inside Python: macOS has no setsid command. If this shell already leads a process group
# (interactive use), setsid fails harmlessly and nohup alone keeps the process alive.
# "-m <module>" is on the command line from the start (sys.argv[2] for the -c code), so status.sh
# and stop.sh recognise the process even before the exec.
nohup "$PY" -c 'import os, sys
try:
    os.setsid()
except OSError:
    pass
os.execv(sys.executable, [sys.executable, "-m", sys.argv[2]])' -m "$MODULE" >>"$LOGFILE" 2>&1 </dev/null &
pid=$!
record "$pid"

deadline=$((SECONDS + WAIT))
while :; do
  if ! kill -0 "$pid" 2>/dev/null; then
    [ "$(head -n 1 "$PIDFILE" 2>/dev/null)" = "$pid" ] && rm -f "$PIDFILE" "$STATEFILE"
    echo "start: FAIL: the backend exited during start; its output ($(gc_tilde "$LOGFILE")):" >&2
    tail -n +"$FIRST_LINE" "$LOGFILE" | tail -n 15 >&2
    exit 1
  fi
  [ "$(gc_http_code "$URL/api/health")" = 200 ] && break
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "start: FAIL: pid $pid is up but $URL/api/health is not 200 after ${WAIT}s" >&2
    echo "start: it is left running; see $(gc_tilde "$LOGFILE"), stop it with stop.sh" >&2
    exit 1
  fi
  sleep 1
done
echo "started pid=$pid url=$URL log=$(gc_tilde "$LOGFILE")"
