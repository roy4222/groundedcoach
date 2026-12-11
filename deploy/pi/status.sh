#!/usr/bin/env bash
# Is the backend on THIS host running? Read-only: never starts, stops or cleans anything.
#   bash deploy/pi/status.sh
# Prints "running pid=<n> url=http://127.0.0.1:<port> health=<http code> ..." or "not running".
# The port is the one start.sh used (from run/gc-backend.state). Under systemd (unit active) it
# prints "managed by systemd", the pid and the health code.
# Env: GC_DEPLOY_ROOT, GC_API_PORT (only when there is no state file), GC_SYSTEMD_UNIT,
#   GC_BACKEND_MODULE.
# Exit: 0 running and /api/health is 200; 1 running but health is not 200; 2 bad root;
#   3 not running.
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
    echo "status: unknown argument $1" >&2
    exit 2
    ;;
esac
ROOT="$(gc_resolve_root "${GC_DEPLOY_ROOT:-}")" || exit 2
gc_backend_paths "$ROOT"
port="$(gc_state port)"
port="${port:-${GC_API_PORT:-8080}}"
url="http://127.0.0.1:$port"

if gc_systemd_active "$UNIT"; then
  code="$(gc_http_code "$url/api/health")"
  echo "managed by systemd ($UNIT is active) pid=$(head -n 1 "$PIDFILE" 2>/dev/null) url=$url health=$code"
  [ "$code" = 200 ] && exit 0 || exit 1
fi
if [ ! -f "$PIDFILE" ]; then
  echo "not running"
  exit 3
fi
pid="$(head -n 1 "$PIDFILE")"
gc_backend_check "$pid" "$MODULE" "$(gc_state started)"
case $? in
  1)
    echo "not running (stale pidfile: pid $pid is gone)"
    exit 3
    ;;
  2)
    echo "not running (pid $pid in the pidfile is another program now)"
    exit 3
    ;;
esac
code="$(gc_http_code "$url/api/health")"
echo "running pid=$pid url=$url health=$code commit=$(gc_state commit) since=\"$(gc_state since)\""
gc_tilde "log: $LOGFILE"
[ "$code" = 200 ] && exit 0 || exit 1
