#!/usr/bin/env bash
# Stop the backend that start.sh started on THIS host: only the pid in $GC_DEPLOY_ROOT/run/
# gc-backend.pid, and only after checking that this pid still is our backend (command line has
# "-m groundedcoach.api", start time as recorded). Never by name (no pkill/killall).
#   bash deploy/pi/stop.sh
# Sends TERM, waits GC_STOP_TIMEOUT seconds (default 20), then KILL to that same pid.
# Env: GC_DEPLOY_ROOT, GC_STOP_TIMEOUT, GC_BACKEND_MODULE.
# Exit: 0 stopped, or it was not running (a stale pidfile is removed); 1 still running after KILL;
#   2 refused: the pid in the pidfile belongs to another program now (nothing is signalled, the
#   pidfile stays), or a bad root.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/pi/lib.sh
. "$HERE/lib.sh"

case "${1:-}" in
  "") ;;
  -h | --help)
    awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "$0"
    exit 0
    ;;
  *)
    echo "stop: unknown argument $1" >&2
    exit 2
    ;;
esac
ROOT="$(gc_resolve_root "${GC_DEPLOY_ROOT:-}")" || exit 2
gc_backend_paths "$ROOT"

if [ ! -f "$PIDFILE" ]; then
  echo "not running (no pidfile)"
  exit 0
fi
pid="$(head -n 1 "$PIDFILE")"
gc_backend_check "$pid" "$MODULE" "$(gc_state started)"
case $? in
  1)
    rm -f "$PIDFILE" "$STATEFILE"
    echo "not running (removed the stale pidfile for pid $pid)"
    exit 0
    ;;
  2)
    echo "stop: refuse: pid $pid is not the gc backend any more ($(gc_proc_name "$pid")); nothing sent" >&2
    echo "stop: check it by hand; remove $(gc_tilde "$PIDFILE") once you are sure" >&2
    exit 2
    ;;
esac

kill -TERM "$pid" 2>/dev/null
deadline=$((SECONDS + ${GC_STOP_TIMEOUT:-20}))
while gc_backend_check "$pid" "$MODULE" "$(gc_state started)"; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "stop: pid $pid still up ${GC_STOP_TIMEOUT:-20}s after TERM; sending KILL" >&2
    kill -KILL "$pid" 2>/dev/null
    sleep 1
    if gc_backend_check "$pid" "$MODULE" "$(gc_state started)"; then
      echo "stop: FAIL: pid $pid is still running after KILL; the pidfile stays" >&2
      exit 1
    fi
    break
  fi
  sleep 0.5
done
rm -f "$PIDFILE" "$STATEFILE"
echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) stopped pid=$pid" >>"$LOGFILE"
echo "stopped pid=$pid"
