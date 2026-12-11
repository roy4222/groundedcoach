#!/usr/bin/env bash
# Print the Cloudflare Tunnel config for this host to stdout (template: config.example.yml).
#   bash deploy/tunnel/render.sh [--env-file <file>] > "$GC_DEPLOY_ROOT/tunnel/config.yml"
# Inputs (environment; --env-file only fills names that are not already set):
#   GC_PUBLIC_HOST         public hostname, e.g. gc.example.com                 (required)
#   GC_TUNNEL_ID           tunnel UUID printed by `cloudflared tunnel create`   (required)
#   GC_PORT / GC_API_PORT  backend port on 127.0.0.1 (default 8080; if both are set they must match)
#   GC_TUNNEL_CREDENTIALS  credentials JSON (default ~/.cloudflared/<GC_TUNNEL_ID>.json)
#   GC_TUNNEL_PROTOCOL     auto|http2|quic (optional; http2 when outbound UDP 7844 is blocked)
# --env-file is read as KEY=VALUE lines for the names above only. It is never sourced: other
# lines (for example keys in a shared env file) are ignored and never printed.
# Exit: 0 printed; 2 bad or missing input (stdout stays empty); 3 config.example.yml changed shape.
set -u

HERE=$(cd "$(dirname "$0")" && pwd)
TEMPLATE=$HERE/config.example.yml
KEYS="GC_PUBLIC_HOST GC_TUNNEL_ID GC_PORT GC_API_PORT GC_TUNNEL_CREDENTIALS GC_TUNNEL_PROTOCOL"

die() { echo "render: $*" >&2; exit 2; }
usage() { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; }

env_file=""
while [ $# -gt 0 ]; do
  case "$1" in
    --env-file) [ $# -ge 2 ] || die "--env-file needs a path"; env_file=$2; shift 2 ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

if [ -n "$env_file" ]; then
  [ -f "$env_file" ] && [ -r "$env_file" ] || die "cannot read env file: $env_file"
  for key in $KEYS; do
    [ -n "$(printenv "$key")" ] && continue
    # last matching line wins; optional "export "; optional surrounding quotes
    val=$(sed -n "s/^[[:space:]]*\(export[[:space:]][[:space:]]*\)\{0,1\}$key=//p" "$env_file" | tail -n 1)
    val=${val%$'\r'}
    case "$val" in
      \"*\") val=${val#\"}; val=${val%\"} ;;
      \'*\') val=${val#\'}; val=${val%\'} ;;
    esac
    [ -n "$val" ] && printf -v "$key" '%s' "$val"
  done
fi

host=$(printf '%s' "${GC_PUBLIC_HOST:-}" | tr '[:upper:]' '[:lower:]')
[ -n "$host" ] || die "GC_PUBLIC_HOST is not set (the public hostname, e.g. gc.example.com)"
host_re='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$'
if ! [[ $host =~ $host_re ]] || [ ${#host} -gt 253 ]; then
  die "GC_PUBLIC_HOST must be a plain hostname like gc.example.com (no scheme, port, path or *): '$host'"
fi

id=$(printf '%s' "${GC_TUNNEL_ID:-}" | tr '[:upper:]' '[:lower:]')
[ -n "$id" ] || die "GC_TUNNEL_ID is not set (the UUID that 'cloudflared tunnel create' prints)"
uuid_re='^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
[[ $id =~ $uuid_re ]] || die "GC_TUNNEL_ID must be a tunnel UUID: '$id'"

p1=${GC_PORT:-}
p2=${GC_API_PORT:-}
if [ -n "$p1" ] && [ -n "$p2" ] && [ "$p1" != "$p2" ]; then
  die "GC_PORT ($p1) and GC_API_PORT ($p2) disagree; set both to the port the backend listens on"
fi
port=${p1:-${p2:-8080}}
if ! [[ $port =~ ^[1-9][0-9]{0,4}$ ]] || [ "$port" -gt 65535 ]; then
  die "backend port must be 1-65535: '$port'"
fi

creds=${GC_TUNNEL_CREDENTIALS:-}
if [ -z "$creds" ]; then
  [ -n "${HOME:-}" ] || die "HOME is not set; set GC_TUNNEL_CREDENTIALS to the credentials JSON path"
  creds=$HOME/.cloudflared/$id.json
fi
[[ $creds =~ ^/[A-Za-z0-9._/+-]+$ ]] || die "GC_TUNNEL_CREDENTIALS must be an absolute path without spaces or quotes: '$creds'"
if [ ! -e "$creds" ]; then
  shown=$creds # $HOME as ~ (like gc_tilde in deploy/pi/lib.sh): this may get pasted into a PR
  # shellcheck disable=SC2088 # a literal ~ on purpose
  [ -n "${HOME:-}" ] && [ "$HOME" != / ] && [ "${creds#"$HOME"/}" != "$creds" ] && shown="~/${creds#"$HOME"/}"
  echo "render: note: credentials file not there yet ($shown); fine for 'ingress validate', 'tunnel run' needs it" >&2
fi

proto=${GC_TUNNEL_PROTOCOL:-}
case "$proto" in
  "" | auto | http2 | quic) ;;
  *) die "GC_TUNNEL_PROTOCOL must be auto, http2 or quic: '$proto'" ;;
esac

# Replace exactly one line of each kind and check the template still has the shape we rely on:
# one ^/api/ path rule, and the 404 catch-all as the last rule.
out=$(awk -v id="$id" -v creds="$creds" -v host="$host" -v port="$port" -v proto="$proto" '
  /^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
  /^tunnel: / { print "tunnel: " id; n_id++; last = ""; next }
  /^credentials-file: / {
    print "credentials-file: " creds; n_creds++
    if (proto != "") print "protocol: " proto
    last = ""; next
  }
  /^  - hostname: / { print "  - hostname: " host; n_host++; last = ""; next }
  /^    path: \^\/api\/$/ { print; n_path++; last = ""; next }
  /^    service: http:\/\/127\.0\.0\.1:[0-9]+$/ {
    print "    service: http://127.0.0.1:" port; n_svc++; last = ""; next
  }
  { print; last = $0 }
  END {
    if (n_id != 1 || n_creds != 1 || n_host != 1 || n_path != 1 || n_svc != 1) exit 3
    if (last != "  - service: http_status:404") exit 3
  }
' "$TEMPLATE")
rc=$?
if [ "$rc" != 0 ]; then
  echo "render: $TEMPLATE no longer has the expected shape (one ^/api/ rule, 404 catch-all last)" >&2
  exit 3
fi

printf '%s\n' \
  "# Generated by deploy/tunnel/render.sh from deploy/tunnel/config.example.yml. Do not commit." \
  "# Only https://$host/api/... reaches 127.0.0.1:$port; every other path or hostname gets 404." \
  "$out"
