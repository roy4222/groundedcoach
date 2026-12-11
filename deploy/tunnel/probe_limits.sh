#!/usr/bin/env bash
# Upload a large file through the public entry and report who blocks it: Cloudflare's edge or the backend.
#   bash deploy/tunnel/probe_limits.sh [--url <upload URL>] [--size-mb <N>]
# Defaults: --url https://$GC_PUBLIC_HOST/api/jobs, --size-mb 120 (the edge limit depends on the zone's
# plan, 100 MB on Free; once D7a1 is merged the backend cap is GC_UPLOAD_MAX_BYTES, 95 MB, checked
# before the demo code). Sends a multipart POST (field "video", N MB of zeros) WITHOUT the demo code;
# no demo code ever goes through this script. It keeps nothing (the temp file is deleted on exit), but
# a size the backend accepts while it runs open (GC_API_OPEN=1) may become a real job.
# Prints one key=value line per fact; the last line is blocked_by=cloudflare|backend|none|unknown.
# Exit: 0 got an HTTP answer (whatever it was); 2 usage error; 3 no HTTP answer at all.
set -u

die() { echo "probe: $*" >&2; exit 2; }
url=""
size_mb=120
while [ $# -gt 0 ]; do
  case "$1" in
    --url) [ $# -ge 2 ] || die "--url needs a value"; url=$2; shift 2 ;;
    --size-mb) [ $# -ge 2 ] || die "--size-mb needs a value"; size_mb=$2; shift 2 ;;
    -h | --help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done
[[ $size_mb =~ ^[1-9][0-9]{0,3}$ ]] || die "--size-mb must be 1-9999"
if [ -z "$url" ]; then
  [ -n "${GC_PUBLIC_HOST:-}" ] || die "set GC_PUBLIC_HOST or pass --url"
  url="https://$GC_PUBLIC_HOST/api/jobs"
fi
case "$url" in http://* | https://*) ;; *) die "--url must start with http:// or https://" ;; esac
command -v curl > /dev/null || die "curl is not installed"

tmp=$(mktemp -d "${TMPDIR:-/tmp}/gc-probe.XXXXXX") || die "cannot create a temp dir"
trap 'rm -rf "$tmp"' EXIT
: > "$tmp/body"
: > "$tmp/headers"
dd if=/dev/zero of="$tmp/probe.mp4" bs=1048576 count="$size_mb" 2> /dev/null || die "cannot write $size_mb MB to $tmp"

echo "url=$url"
echo "size_mb=$size_mb"
code=$(curl -sS -o "$tmp/body" -D "$tmp/headers" -w '%{http_code}' --max-time "${GC_PROBE_TIMEOUT:-300}" \
  -F "video=@$tmp/probe.mp4;type=video/mp4" -F "exercise=probe" -F "user_id=probe" \
  "$url" 2> "$tmp/err")
curl_rc=$?
[ -n "$code" ] || code=000
echo "status=$code"
echo "curl_rc=$curl_rc"
if [ "$code" = 000 ]; then
  echo "curl_error=$(tr '\n' ' ' < "$tmp/err")"
  echo "verdict=no HTTP answer: connection refused, reset or timed out before any status line"
  echo "blocked_by=unknown"
  exit 3
fi

header() { # last value of header $1 (case-insensitive), CR stripped
  tr -d '\r' < "$tmp/headers" | grep -i "^$1:" | tail -n 1 | sed 's/^[^:]*:[[:space:]]*//'
}
ctype=$(header content-type)
server=$(header server)
cf_ray=$(header cf-ray)
echo "content_type=${ctype:-none}"
echo "server=${server:-none}"
echo "cf_ray=$([ -n "$cf_ray" ] && echo yes || echo no)"
body=$(head -c 400 "$tmp/body" | tr '\n\r' '  ')
echo "body_start=${body:0:160}"

# Cloudflare marks proxied answers with server: cloudflare and cf-ray, so headers cannot tell who
# answered. The body can: the backend answers in JSON (errors as {"error": {...}}, C1c), the edge
# answers with its own HTML page that names Cloudflare.
who=unknown
if [[ $ctype == *json* ]]; then
  who=backend
elif printf '%s' "$body" | grep -qi 'cloudflare'; then
  who=cloudflare
fi
case "$code:$who" in
  413:backend) by=backend verdict="the backend refused the size (GC_UPLOAD_MAX_BYTES)" ;;
  413:cloudflare) by=cloudflare verdict="the Cloudflare edge refused the size before the tunnel" ;;
  413:*) by=unknown verdict="HTTP 413 from an unknown source (see body_start)" ;;
  *:backend | 2??:*)
    by=none
    verdict="$size_mb MB got past every size limit; the backend answered HTTP $code"
    ;;
  *:cloudflare) by=unknown verdict="Cloudflare answered HTTP $code: not a size limit (tunnel or backend down?)" ;;
  *) by=unknown verdict="HTTP $code; could not tell who answered (see body_start)" ;;
esac
echo "verdict=$verdict"
echo "blocked_by=$by"
exit 0
