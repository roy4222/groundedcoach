#!/usr/bin/env bash
# Tailnet-only HTTPS entry to the local backend with `tailscale serve`. Never Funnel, never `serve reset`.
#   bash deploy/tailscale/serve.sh on      https://<this machine>.<tailnet>.ts.net/api/... -> http://127.0.0.1:$GC_PORT/api/...
#   bash deploy/tailscale/serve.sh status  tailscale's own status, then whether our entry is on and Funnel is off
#   bash deploy/tailscale/serve.sh off     remove only our entry (same port + path + target); others stay
# Env: GC_PORT or GC_API_PORT (backend port, default 8080; must match if both are set),
#      GC_TS_HTTPS_PORT (default 443; use 8443 when 443 is taken), GC_TS_SERVE_PATH (default /api;
#      "/" exposes the whole backend, still tailnet only).
# Tailscale strips the mount path before proxying, so the target carries the same path back
# (/api/health -> strip /api -> /health -> target .../api -> /api/health).
# Exit: 0 ok; 1 tailscale failed; 2 usage or env error; 3 refused (port or path belongs to another
# entry, or Funnel is on there); 4 tailscale denied access (Boss: sudo tailscale set --operator=$USER).
set -u

die() { echo "serve: $*" >&2; exit "${2:-2}"; }
usage() { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; }

cmd=${1:-}
case "$cmd" in
  on | off | status) ;;
  -h | --help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac
[ $# -eq 1 ] || die "one command at most"

p1=${GC_PORT:-}
p2=${GC_API_PORT:-}
if [ -n "$p1" ] && [ -n "$p2" ] && [ "$p1" != "$p2" ]; then
  die "GC_PORT ($p1) and GC_API_PORT ($p2) disagree; set both to the port the backend listens on"
fi
port=${p1:-${p2:-8080}}
hport=${GC_TS_HTTPS_PORT:-443}
mount=${GC_TS_SERVE_PATH:-/api}
for v in "$port" "$hport"; do
  if ! [[ $v =~ ^[1-9][0-9]{0,4}$ ]] || [ "$v" -gt 65535 ]; then die "port must be 1-65535: '$v'"; fi
done
if [ "$mount" = / ]; then
  target="http://127.0.0.1:$port"
else
  [[ $mount =~ ^(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+$ ]] || die "GC_TS_SERVE_PATH must look like /api (no trailing slash): '$mount'"
  target="http://127.0.0.1:$port$mount"
fi

command -v tailscale > /dev/null || die "tailscale is not installed" 4
command -v python3 > /dev/null || die "python3 is needed to read tailscale's JSON" 2

# Read `tailscale serve status --json`; print seven lines about our HTTPS port and path:
# state (ours|foreign|none), funnel (0|1), tcp (0|1), what holds our path when foreign,
# our URL when ours, the other paths on the same port (left alone), and which of those are
# parents of our path (e.g. "/"): adding ours would take our path's requests away from them.
inspect() {
  local json
  json=$(tailscale serve status --json 2> "$errf") || return 1
  printf '%s' "$json" | python3 -I -c '
import json, sys
hport, mount, target = sys.argv[1:4]
raw = sys.stdin.read().strip()
cfg = (json.loads(raw) if raw else None) or {}
state, other, url, others, parents = "none", "", "", set(), set()
for hostport, web in (cfg.get("Web") or {}).items():
    host, _, p = hostport.rpartition(":")
    if p != hport:
        continue
    handlers = (web or {}).get("Handlers") or {}
    others.update(m for m in handlers if m != mount)
    parents.update(m for m in handlers if m != mount and (m == "/" or mount.startswith(m.rstrip("/") + "/")))
    h = handlers.get(mount)
    if h is None:
        continue
    if h.get("Proxy") == target and state != "foreign":
        state = "ours"
        url = "https://" + host + ("" if hport == "443" else ":" + hport) + mount
    else:
        state = "foreign"
        other = h.get("Proxy") or ",".join(sorted(h)) or "an empty entry"
funnel = any(on and hp.rpartition(":")[2] == hport for hp, on in (cfg.get("AllowFunnel") or {}).items())
tcp = bool(((cfg.get("TCP") or {}).get(hport) or {}).get("TCPForward"))
for v in (state, int(funnel), int(tcp), other, url, ",".join(sorted(others)), ",".join(sorted(parents))):
    print(str(v).replace("\n", " "))
' "$hport" "$mount" "$target"
}

errf=$(mktemp "${TMPDIR:-/tmp}/gc-serve.XXXXXX") || die "cannot create a temp file"
trap 'rm -f "$errf"' EXIT

denied_or_fail() { # $1 = what failed; tailscale's output is in $errf (already shown by run_ts)
  [ -n "${shown:-}" ] || cat "$errf" >&2
  if grep -qiE 'access denied|permission denied|operator' "$errf"; then
    echo "serve: tailscale refused this user. Ask Boss to run once: sudo tailscale set --operator=\$USER" >&2
    echo "serve: (this script never uses sudo)" >&2
    exit 4
  fi
  echo "serve: if it asked to enable HTTPS, Boss turns on MagicDNS and HTTPS certificates in the Tailscale admin console" >&2
  die "$1 failed" 1
}

load() {
  local out
  shown=""
  out=$(inspect) || denied_or_fail "tailscale serve status --json"
  { read -r state; read -r funnel; read -r tcp; read -r other; read -r url; read -r others; read -r parents; } <<< "$out"
}

refuse_if_not_ours() {
  if [ "$funnel" = 1 ]; then
    die "Funnel is on for port $hport; this entry must stay tailnet only. Use GC_TS_HTTPS_PORT=8443" 3
  fi
  if [ "$tcp" = 1 ]; then
    die "port $hport is used for TCP forwarding by another entry; use GC_TS_HTTPS_PORT=8443" 3
  fi
  if [ "$state" = foreign ]; then
    die "port $hport path $mount already points to $other (not ours); left alone. Use GC_TS_HTTPS_PORT=8443" 3
  fi
  if [ -n "$parents" ]; then
    die "port $hport already serves $parents for another entry; adding $mount would take its $mount requests. Use GC_TS_HTTPS_PORT=8443" 3
  fi
}

run_ts() { # tailscale, output shown and kept in $errf; time limit when `timeout` exists
  local rc
  shown=1
  if command -v timeout > /dev/null; then
    timeout 60 tailscale "$@" 2>&1 | tee "$errf"
    rc=${PIPESTATUS[0]}
  else
    echo "serve: note: no 'timeout' here; if tailscale waits for HTTPS to be enabled, open its URL or press Ctrl-C" >&2
    tailscale "$@" 2>&1 | tee "$errf"
    rc=${PIPESTATUS[0]}
  fi
  return "$rc"
}

case "$cmd" in
  status)
    tailscale serve status 2> "$errf" || denied_or_fail "tailscale serve status"
    load
    echo "---"
    echo "entry: https port $hport, path $mount -> $target"
    case "$state" in
      ours) echo "ours: on ($url)" ;;
      foreign) echo "ours: off (path taken by $other)" ;;
      *) echo "ours: off" ;;
    esac
    echo "other paths on port $hport: ${others:-none}"
    echo "funnel on port $hport: $([ "$funnel" = 1 ] && echo ON || echo off)"
    ;;
  on)
    load
    if [ "$state" = ours ] && [ "$funnel" = 0 ]; then
      echo "already on: $url -> $target (tailnet only)"
      exit 0
    fi
    refuse_if_not_ours
    run_ts serve --bg --https="$hport" --set-path="$mount" "$target" ||
      denied_or_fail "tailscale serve --bg --https=$hport --set-path=$mount $target"
    load
    if [ "$state" != ours ] || [ "$funnel" = 1 ]; then
      die "after 'on' the entry is state=$state funnel=$funnel; check 'tailscale serve status'" 1
    fi
    echo "on: $url -> $target (tailnet only, no Funnel)"
    [ -z "$others" ] || echo "other paths on port $hport (left as they are): $others"
    ;;
  off)
    load
    if [ "$state" = none ]; then
      echo "already off: nothing on port $hport path $mount"
      exit 0
    fi
    if [ "$state" = foreign ]; then
      die "port $hport path $mount points to $other, not to $target; not removing someone else's entry" 3
    fi
    run_ts serve --https="$hport" --set-path="$mount" off ||
      denied_or_fail "tailscale serve --https=$hport --set-path=$mount off"
    load
    [ "$state" = none ] || die "after 'off' the entry is still state=$state; check 'tailscale serve status'" 1
    echo "off: removed port $hport path $mount; other serve entries untouched"
    [ -z "$others" ] || echo "still on port $hport: $others"
    ;;
esac
