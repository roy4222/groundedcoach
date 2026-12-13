# shellcheck shell=bash
# Shared helpers for deploy/pi/*.sh. Sourced, never run. Must work in bash 3.2 (macOS /bin/bash).
# push.sh also pipes this file (followed by probe_deps.sh) into `bash -s` on the target.

# shellcheck disable=SC2088 # a literal ~, expanded by gc_resolve_root against the target's home
GC_DEFAULT_ROOT='~/fitness_coach/gc-final'
GC_ROOT_RULE='refuse: deploy root must be under ~/fitness_coach'

# gc_resolve_root <raw> [home]: print the absolute deploy root, or print GC_ROOT_RULE on stderr and
# return 2. <raw> empty = GC_DEFAULT_ROOT. A leading ~ is expanded against [home] (default $HOME;
# push.sh passes the target's home). Allowed: strictly below <home>/fitness_coach/, with no ".",
# ".." or empty path component, and only letters, digits and . _ - / (no spaces or quotes: the
# root ends up in command lines sent over ssh). The check is on the path string only.
gc_resolve_root() {
  local raw="${1:-}" home="${2:-$HOME}" root
  while [ "${home%/}" != "$home" ]; do home="${home%/}"; done
  [ -n "$raw" ] || raw="$GC_DEFAULT_ROOT"
  # shellcheck disable=SC2088 # matching a literal ~ on purpose
  case "$raw" in
    "~") root="$home" ;;
    "~/"*) root="$home/${raw#"~/"}" ;;
    *) root="$raw" ;;
  esac
  while [ "${root%/}" != "$root" ]; do root="${root%/}"; done
  case "$root/" in
    */./* | */../* | *//* | *[!A-Za-z0-9._/-]*)
      echo "$GC_ROOT_RULE" >&2
      return 2
      ;;
  esac
  case "$root" in
    "$home"/fitness_coach/?*) printf '%s\n' "$root" ;;
    *)
      echo "$GC_ROOT_RULE" >&2
      return 2
      ;;
  esac
}

# gc_keep_writes_inside <root>: point the per-user cache/config/data dirs and TMPDIR into <root>.
# Libraries write there on import (onnxruntime its device id in ~/.cache/Microsoft, matplotlib a
# font cache), pip and uv unpack into TMPDIR, and nothing may be written outside the deploy root.
# Only sets variables; a script that really runs things creates <root>/.tmp first.
gc_keep_writes_inside() {
  export XDG_CACHE_HOME="$1/.cache" XDG_CONFIG_HOME="$1/.config" \
    XDG_DATA_HOME="$1/.local/share" XDG_STATE_HOME="$1/.local/state" \
    MPLCONFIGDIR="$1/.config/matplotlib" TMPDIR="$1/.tmp"
}

# gc_tilde <text>: replace this host's $HOME with ~ (output may be pasted into a PR; no user names).
gc_tilde() {
  local t='~'
  printf '%s\n' "${1//"$HOME"/$t}"
}

# gc_shq <word>: quote one word for a POSIX shell command line (used to build ssh command strings).
gc_shq() {
  local q="'" s
  s=${1//$q/$q\\$q$q}
  printf "'%s'" "$s"
}

# gc_pick_python: print the interpreter to use (GC_DEPLOY_PYTHON, else python3.13, else python3).
gc_pick_python() {
  local py="${GC_DEPLOY_PYTHON:-}"
  if [ -z "$py" ]; then
    if command -v python3.13 >/dev/null 2>&1; then py=python3.13; else py=python3; fi
  fi
  command -v "$py" 2>/dev/null || {
    echo "python not found: $py (set GC_DEPLOY_PYTHON)" >&2
    return 1
  }
}

# gc_probe_pins <project dir>: the probe's requirement lines, one per line, taken from uv.lock with
# `uv export` (markers kept, e.g. "numpy==2.5.4 ; python_full_version >= '3.12'"), so pip on the
# target picks the entry for its own Python: the probe tests exactly what install.sh installs.
# A package uv.lock does not have yet gets a fallback pin (mediapipe: the version the 12/10 Pi
# check and ROY-670 used); any other missing package is an error, never an unpinned spec.
# uv: GC_UV, else `uv` on PATH (the dev machine has it; on the target, .uv-venv/bin/uv).
GC_PROBE_NAMES='fastmcp mcp onnxruntime opencv-python-headless numpy aiortc av mediapipe'
gc_probe_pins() {
  local uv="${GC_UV:-uv}" out lines name
  out="$(UV_NO_CACHE=1 "$uv" export --frozen --no-dev --extra live --no-hashes --no-emit-project --no-header \
    --no-annotate --project "$1" 2>&1)" || {
    echo "probe: uv export failed in $1: $out" >&2
    return 1
  }
  for name in $GC_PROBE_NAMES; do
    lines="$(printf '%s\n' "$out" | grep -E "^$name==" || true)"
    if [ -n "$lines" ]; then
      printf '%s\n' "$lines"
    elif [ "$name" = mediapipe ]; then
      echo "mediapipe==1.3.0"
    else
      echo "probe: $name is not in uv.lock" >&2
      return 1
    fi
  done
}

# ---- backend process (start.sh / stop.sh / status.sh) -----------------------------------------
# Files under <root>/run: gc-backend.pid (the pid only), gc-backend.state (key=value: port,
# started, since, module, commit), gc-backend.log (stdout+stderr, appended), start.lock/ (only
# while a start.sh runs).

# gc_backend_paths <root>: set RUN_DIR PIDFILE STATEFILE LOGFILE MODULE UNIT.
# shellcheck disable=SC2034 # these names are read by start.sh, stop.sh and status.sh
gc_backend_paths() {
  RUN_DIR="$1/run"
  PIDFILE="$RUN_DIR/gc-backend.pid"
  STATEFILE="$RUN_DIR/gc-backend.state"
  LOGFILE="$RUN_DIR/gc-backend.log"
  MODULE="${GC_BACKEND_MODULE:-groundedcoach.api}"
  UNIT="${GC_SYSTEMD_UNIT:-gc-backend.service}"
}

# gc_state <key>: a value from STATEFILE (empty when missing).
gc_state() {
  [ -f "$STATEFILE" ] || return 0
  sed -n "s/^$1=//p" "$STATEFILE" | head -n 1
}

# gc_proc_started <pid>: what identifies one run of a process, fixed for its whole life, so a
# reused pid gives a different value. Linux: boot id plus the start tick in /proc/<pid>/stat
# (field 22). Not the wall-clock start time: ps derives that from the current clock and TZ, and the
# Pi 5 has no RTC battery, so its clock jumps when NTP syncs after boot. Elsewhere (macOS, no
# /proc): the ps start time in UTC.
gc_proc_started() {
  local stat boot
  if [ -r "/proc/$1/stat" ]; then
    stat="$(cat "/proc/$1/stat" 2>/dev/null)" || return 0
    stat="${stat##*) }" # drop "pid (comm) "; comm may hold spaces. Field 3 (state) comes first.
    boot="$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"
    # shellcheck disable=SC2086 # split the numeric fields on purpose
    set -- $stat
    printf 'linux:%s:%s\n' "$boot" "${20:-}"
    return 0
  fi
  gc_proc_since "$1"
}

# gc_proc_since <pid>: the start time for people to read, in UTC.
gc_proc_since() {
  TZ=UTC LC_ALL=C ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ //; s/ $//; s/$/ UTC/'
}

# gc_seconds <name> <value>: print <value> when it is a whole number of seconds, else complain on
# stderr and return 2 (checked before anything is started or signalled).
gc_seconds() {
  case "$2" in
    '' | *[!0-9]*)
      echo "$1 must be a whole number of seconds, got '$2'" >&2
      return 2
      ;;
  esac
  printf '%s\n' "$2"
}

# gc_start_lock: one start.sh at a time per root (check, spawn and record are not atomic). The
# lock is the directory RUN_DIR/start.lock holding the owner's pid; a lock whose owner is gone is
# taken over. Return 1 when another start.sh holds it. gc_start_unlock releases it (only our own).
gc_start_lock() {
  local owner
  LOCKDIR="$RUN_DIR/start.lock"
  if mkdir "$LOCKDIR" 2>/dev/null; then
    printf '%s\n' "$$" >"$LOCKDIR/pid"
    return 0
  fi
  owner="$(head -n 1 "$LOCKDIR/pid" 2>/dev/null)"
  if [ -z "$owner" ]; then # the owner may be between mkdir and writing its pid
    sleep 1
    owner="$(head -n 1 "$LOCKDIR/pid" 2>/dev/null)"
  fi
  case "$owner" in *[!0-9]*) owner="" ;; esac
  if [ -n "$owner" ] && kill -0 "$owner" 2>/dev/null; then
    echo "start: another start.sh (pid $owner) is starting the backend; wait for it, then run status.sh" >&2
    return 1
  fi
  echo "start: taking over a lock left by a start.sh that is gone (pid ${owner:-unknown})" >&2
  printf '%s\n' "$$" >"$LOCKDIR/pid"
}
gc_start_unlock() {
  [ -n "${LOCKDIR:-}" ] || return 0
  if [ "$(head -n 1 "$LOCKDIR/pid" 2>/dev/null)" = "$$" ]; then
    rm -f "$LOCKDIR/pid"
    rmdir "$LOCKDIR" 2>/dev/null
  fi
  return 0
}

# gc_backend_check <pid> <module> [started]: 0 = that pid is our backend (its command line has
# "-m <module>" and, when recorded, the same gc_proc_started value); 1 = no such process; 2 = some
# other process has that pid now. macOS shows the framework Python path in ps, not the venv path,
# so the module and the start identity are what identify the backend. start.sh spawns the backend
# with "-m <module>" already on its first command line (before the exec), so there is no moment
# when it looks like another program.
gc_backend_check() {
  local pid="$1" module="$2" started="${3:-}" cmd
  case "$pid" in '' | *[!0-9]*) return 1 ;; esac
  cmd="$(ps -o command= -p "$pid" 2>/dev/null)" || return 1
  [ -n "$cmd" ] || return 1
  case " $cmd " in *" -m $module "*) ;; *) return 2 ;; esac
  if [ -n "$started" ] && [ "$(gc_proc_started "$pid")" != "$started" ]; then return 2; fi
  return 0
}

# gc_proc_name <pid>: the program name only (never the arguments: they may hold secrets).
gc_proc_name() {
  local cmd
  cmd="$(ps -o command= -p "$1" 2>/dev/null)"
  cmd="${cmd%% *}"
  printf '%s\n' "${cmd##*/}"
}

# gc_pose_check <python> <root>: can the configured pose backend be built on this host (model
# file there, libraries load)? Builds it once with the backend's own code and environment (the
# backend's config loads GC_ENV_FILE itself; this shell never reads it) and prints "pose: ..."
# lines on stderr, paths with ~. A missing MediaPipe model also prints the command that fetches it
# into GC_MODEL_DIR. Return 0 = ready, or not needed (fixture runner: it never analyses videos, so
# a warning only); 1 = the real runner (GC_API_RUNNER=orchestrator) would fail on the first upload.
# There is no fallback to another backend. GC_POSE_CHECK=0 skips it (tests with a stand-in module).
GC_POSE_CHECK_PY='import os, sys
try:
    import groundedcoach.config  # noqa: F401  loads GC_ENV_FILE the way the backend does
    from groundedcoach.errors import GCError
    from groundedcoach.vision.backends import make_backend
    from groundedcoach.vision.settings import load_pose_settings
except Exception as e:
    print(f"pose: cannot check the pose backend: {type(e).__name__}: {e}")
    sys.exit(1)
fixture = (os.environ.get("GC_API_RUNNER") or "fixture") == "fixture"
size = ""
try:
    ps = load_pose_settings()
    if ps.backend == "mediapipe":
        from groundedcoach.vision.backends.mediapipe import model_size
        size = model_size()
    backend = make_backend(settings=ps)
    name = backend.meta().get("pose") or ps.backend
    backend.close()
except Exception as e:  # GCError is the expected one; a native library error is handled alike
    print(f"pose: {e}" if isinstance(e, GCError) else f"pose: {type(e).__name__}: {e}")
    if size:
        print(f"pose-fetch: {size}")
    if fixture:
        print("pose: warning only: the fixture runner does not analyse videos; "
              "GC_API_RUNNER=orchestrator would fail on the first upload")
        sys.exit(0)
    sys.exit(1)
print(f"pose: {name} ready")'

gc_pose_check() {
  local py="$1" root="$2" out rc line t='~' cmd
  [ "${GC_POSE_CHECK:-1}" = 0 ] && return 0
  out="$("$py" -c "$GC_POSE_CHECK_PY" 2>&1)"
  rc=$?
  out="${out//"$HOME"/$t}"
  if ! printf '%s\n' "$out" | grep -q '^pose: '; then
    echo "pose: the pose check crashed (rc=$rc):" >&2
    printf '%s\n' "$out" | tail -n 5 >&2
    return 1
  fi
  printf '%s\n' "$out" | while IFS= read -r line; do
    case "$line" in
      "pose-fetch: "*)
        cmd="cd $root/app && PATH=$root/.venv/bin:\$PATH UV_PROJECT_ENVIRONMENT=$root/.venv"
        cmd="$cmd GC_MODEL_DIR=$GC_MODEL_DIR scripts/fetch_pose_models.sh ${line#pose-fetch: }"
        printf 'pose: fetch it on this host (downloads into GC_MODEL_DIR):\n  %s\n' "${cmd//"$HOME"/$t}"
        ;;
      "pose: "*" ready") printf '%s\n' "$line" >&3 ;;
      "pose: "*) printf '%s\n' "$line" ;;
    esac
  done 3>&1 >&2 # fd 3 = stdout for the "ready" line, the rest to stderr
  [ "$rc" = 0 ] && return 0
  return 1
}

# gc_http_code <url>: HTTP status of a GET (000 when nothing answers).
gc_http_code() {
  if command -v curl >/dev/null 2>&1; then
    curl -s -o /dev/null -m 3 -w '%{http_code}' "$1" 2>/dev/null || true
  else
    python3 - "$1" <<'PY' 2>/dev/null || echo 000
import sys
import urllib.error
import urllib.request

try:
    print(urllib.request.urlopen(sys.argv[1], timeout=3).status)
except urllib.error.HTTPError as e:
    print(e.code)
PY
  fi
}

# gc_port_busy <port>: 0 when something already accepts connections on 127.0.0.1:<port>.
gc_port_busy() {
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null
}

# gc_systemd_active <unit>: 0 when systemd (system or user) runs <unit>. Read-only query.
gc_systemd_active() {
  command -v systemctl >/dev/null 2>&1 || return 1
  systemctl is-active --quiet "$1" 2>/dev/null || systemctl --user is-active --quiet "$1" 2>/dev/null
}
