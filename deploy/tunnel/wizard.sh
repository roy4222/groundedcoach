#!/usr/bin/env bash
# shellcheck disable=SC2016  # step commands are single-quoted on purpose: printed as written
# Guided Cloudflare Tunnel setup for the GroundedCoach backend. Boss runs it on the Pi (D7a5).
#   bash deploy/tunnel/wizard.sh            interactive: each step shows the command, asks, runs it,
#                                           then runs the check; re-run any time, done steps are skipped
#   bash deploy/tunnel/wizard.sh --dry-run  print every step (what to run, how to confirm, where to look
#                                           when it fails) and execute nothing at all
# Inputs: GC_PUBLIC_HOST (asked when unset; placeholders like gc.example.com are refused), GC_TUNNEL_NAME
# (default gc-pi), GC_DEPLOY_ROOT (default ~/fitness_coach/gc-final), GC_PORT or GC_API_PORT (default
# 8080), GC_TUNNEL_PROTOCOL (optional). The tunnel ID always comes from tunnel.env (step 6).
# Run it as your normal user: steps that need root say so and call sudo themselves.
# Exit: 0 finished (or dry run printed); 1 you quit at a step; 2 usage error or placeholder host.
set -u

DRY=0
case "${1:-}" in
  --dry-run) DRY=1 ;;
  "") ;;
  -h | --help) sed -n '3,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) sed -n '3,12p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
[ $# -le 1 ] || { echo "wizard: one option at most" >&2; exit 2; }

GC_APP=$(cd "$(dirname "$0")/../.." && pwd)
GC_DEPLOY_ROOT=${GC_DEPLOY_ROOT:-${HOME:-}/fitness_coach/gc-final}
GC_TUNNEL_NAME=${GC_TUNNEL_NAME:-gc-pi}
GC_PORT=${GC_PORT:-${GC_API_PORT:-8080}}
GC_PUBLIC_HOST=${GC_PUBLIC_HOST:-}
# Protocol: the environment wins, else what step 6 saved last time (read here, never sourced).
GC_TUNNEL_PROTOCOL=${GC_TUNNEL_PROTOCOL:-}
if [ -z "$GC_TUNNEL_PROTOCOL" ] && [ -r "$GC_DEPLOY_ROOT/tunnel/tunnel.env" ]; then
  while IFS= read -r line || [ -n "$line" ]; do # same forms as render.sh: export, quotes, CRLF
    line=${line%$'\r'}
    line=${line#export }
    case "$line" in GC_TUNNEL_PROTOCOL=*) GC_TUNNEL_PROTOCOL=${line#GC_TUNNEL_PROTOCOL=} ;; esac
  done < "$GC_DEPLOY_ROOT/tunnel/tunnel.env"
  case "$GC_TUNNEL_PROTOCOL" in
    \"*\") GC_TUNNEL_PROTOCOL=${GC_TUNNEL_PROTOCOL#\"}; GC_TUNNEL_PROTOCOL=${GC_TUNNEL_PROTOCOL%\"} ;;
    \'*\') GC_TUNNEL_PROTOCOL=${GC_TUNNEL_PROTOCOL#\'}; GC_TUNNEL_PROTOCOL=${GC_TUNNEL_PROTOCOL%\'} ;;
  esac
fi
case "$GC_TUNNEL_PROTOCOL" in
  "" | auto | http2 | quic) ;;
  *) echo "wizard: GC_TUNNEL_PROTOCOL must be auto, http2 or quic: '$GC_TUNNEL_PROTOCOL'" >&2; exit 2 ;;
esac
export GC_APP GC_DEPLOY_ROOT GC_TUNNEL_NAME GC_PORT GC_PUBLIC_HOST GC_TUNNEL_PROTOCOL
# The README's rule check exports a placeholder ID; the real one is the tunnel step 5 creates, saved
# by step 6 in tunnel.env, and its credentials file sits at render.sh's default path.
unset GC_TUNNEL_ID GC_TUNNEL_CREDENTIALS

# ---- steps: title | who | run | check | expect | if it fails | flags ------------------------------
# Commands are kept as text with $GC_* left in, so what is printed is exactly what runs (bash -e).
# flags: skip_if_ok = skip when the check already passes; manual = Boss runs it in a second terminal.
N=0
add() {
  N=$((N + 1))
  S_TITLE[N]=$1 S_WHO[N]=$2 S_RUN[N]=$3 S_CHECK[N]=$4 S_EXPECT[N]=$5 S_HINT[N]=$6 S_FLAGS[N]=${7:-}
}

add "The backend answers on this machine" "you" "" \
  'curl -fsS "http://127.0.0.1:$GC_PORT/api/health"' \
  'HTTP 200 and a JSON body with "commit" and "host"' \
  'Start it first: bash "$GC_APP/deploy/pi/start.sh" (from X4a; see deploy/pi/RUNBOOK.md). Other port? quit, export GC_PORT=<the port deploy/pi/status.sh prints>, run the wizard again.'

# The release notes list a SHA-256 per file: take the tag and the sum from the same release, download
# that tag's .deb, and install only when sha256sum -c passes. The temp folder goes either way.
# A subshell with set -e, so a copy pasted into a normal shell stops the same way and leaves no trap.
# The sum's shape is checked before sha256sum -c: a BSD/macOS sha256sum skips a malformed line and
# still exits 0 (GNU exits 1), so an empty sum must never reach it.
read -r -d '' INSTALL_CLOUDFLARED << 'EOF'
( set -e
arch=$(dpkg --print-architecture); deb=cloudflared-linux-$arch.deb
dl=$(mktemp -d); trap 'rm -rf "$dl"' EXIT
curl -fsSL -o "$dl/release.json" https://api.github.com/repos/cloudflare/cloudflared/releases/latest
tag=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["tag_name"])' "$dl/release.json")
sum=$(python3 -I -c 'import json,re,sys; m=re.search(r"^\s*"+re.escape(sys.argv[2])+r":\s*([0-9a-f]{64})\s*$", json.load(open(sys.argv[1]))["body"], re.M); print(m.group(1)) if m else sys.exit("no SHA-256 for "+sys.argv[2]+" in the release notes")' "$dl/release.json" "$deb")
[[ $sum =~ ^[0-9a-f]{64}$ ]] || { echo "no valid SHA-256 for $deb; not installing" >&2; exit 1; }
curl -fL -o "$dl/$deb" "https://github.com/cloudflare/cloudflared/releases/download/$tag/$deb"
echo "$sum  $dl/$deb" | sha256sum -c -
sudo dpkg -i "$dl/$deb" )
EOF

add "Install cloudflared" "you (sudo)" "$INSTALL_CLOUDFLARED" \
  'cloudflared --version' \
  'sha256sum prints "...deb: OK", dpkg installs it, then a line like "cloudflared version 2026.x.y"' \
  'Download failed: check the network and retry; 403 from api.github.com is GitHub'"'"'s hourly limit for this address (common on phone hotspots): wait an hour or use another uplink. "FAILED", "no SHA-256" or "no valid SHA-256": nothing was installed; do not install that file by hand, retry later and tell Roy if it stays. dpkg failed: read its message; nothing else on the Pi depends on this package.' \
  skip_if_ok

add "Outbound port 7844 is reachable" "you" "" \
  'timeout 5 bash -c "</dev/tcp/region1.v2.argotunnel.com/7844" && echo reachable' \
  '"reachable"' \
  'Blocked: this network does not let the tunnel out (it needs TCP or UDP 7844 outbound). Use another uplink (phone hotspot) or ask whoever runs the router. If only UDP is blocked, step 9 logs QUIC errors: quit, export GC_TUNNEL_PROTOCOL=http2, run the wizard again (step 6 saves it in tunnel.env, step 7 re-renders).'

add "Log in to Cloudflare (browser)" "you + a browser" \
  'cloudflared tunnel login' \
  'test -s "$HOME/.cloudflared/cert.pem" && echo "cert ok"' \
  '"cert ok" (~/.cloudflared/cert.pem exists)' \
  'It prints a URL: open it on any device, log in, and pick the zone that $GC_PUBLIC_HOST belongs to. The link expires; run the step again if it timed out.' \
  skip_if_ok

add "Create the named tunnel" "you" \
  'cloudflared tunnel create "$GC_TUNNEL_NAME"' \
  'cloudflared tunnel list --name "$GC_TUNNEL_NAME" -o json | grep -q "\"id\"" && echo "tunnel exists"' \
  '"tunnel exists"' \
  'Never use a Quick Tunnel (trycloudflare.com URL): it changes on every start. The credentials file ~/.cloudflared/<tunnel id>.json is a secret: never copy it into the repo, a PR or a ticket.' \
  skip_if_ok

add "Save the hostname, tunnel ID and protocol outside the repo" "you" \
  'id=$(cloudflared tunnel list --name "$GC_TUNNEL_NAME" -o json | python3 -c "import json,sys; print(json.load(sys.stdin)[0][\"id\"])")
mkdir -p "$GC_DEPLOY_ROOT/tunnel"
(umask 077; printf "GC_PUBLIC_HOST=%s\nGC_TUNNEL_ID=%s\nGC_TUNNEL_PROTOCOL=%s\n" "$GC_PUBLIC_HOST" "$id" "$GC_TUNNEL_PROTOCOL" > "$GC_DEPLOY_ROOT/tunnel/tunnel.env")' \
  'grep -q "^GC_TUNNEL_ID=" "$GC_DEPLOY_ROOT/tunnel/tunnel.env" && test -s "$HOME/.cloudflared/$(sed -n "s/^GC_TUNNEL_ID=//p" "$GC_DEPLOY_ROOT/tunnel/tunnel.env").json" && echo "saved"' \
  '"saved" (tunnel.env has the ID and its credentials file exists)' \
  'No tunnel listed: redo step 5. Credentials file missing: the tunnel was created on another machine; delete it in the dashboard and redo step 5 here.'

add "Render the config; only /api/ may reach the backend" "you" \
  'env -u GC_TUNNEL_ID -u GC_TUNNEL_CREDENTIALS -u GC_TUNNEL_PROTOCOL bash "$GC_APP/deploy/tunnel/render.sh" --env-file "$GC_DEPLOY_ROOT/tunnel/tunnel.env" > "$GC_DEPLOY_ROOT/tunnel/config.yml.new" &&
  mv "$GC_DEPLOY_ROOT/tunnel/config.yml.new" "$GC_DEPLOY_ROOT/tunnel/config.yml"' \
  'cfg="$GC_DEPLOY_ROOT/tunnel/config.yml"
cloudflared tunnel --config "$cfg" ingress validate
cloudflared tunnel --config "$cfg" ingress rule "https://$GC_PUBLIC_HOST/api/health" | grep -q "Matched rule #0"
cloudflared tunnel --config "$cfg" ingress rule "https://$GC_PUBLIC_HOST/mcp" | grep -q "Matched rule #1"
test "$(sed -n "s/^protocol: //p" "$cfg")" = "$GC_TUNNEL_PROTOCOL"   # the protocol step 6 saved
echo "ingress ok: /api/health -> backend (rule #0), /mcp -> 404 (rule #1)"' \
  '"OK", then "ingress ok: ..." (ingress rule always exits 0, so the check reads its text)' \
  'render.sh names what is missing or wrong. Never delete the "path:" line to make something work: that would expose /mcp and every other path. Everything but the hostname comes from tunnel.env: if you changed GC_TUNNEL_PROTOCOL but skipped step 6, quit and run the wizard again, answering y at step 6.'

add "Point DNS at the tunnel" "you" \
  'cloudflared tunnel route dns "$GC_TUNNEL_NAME" "$GC_PUBLIC_HOST"' \
  'getent hosts "$GC_PUBLIC_HOST"' \
  'one or more addresses (Cloudflare'"'"'s: the record is a proxied CNAME to <tunnel id>.cfargotunnel.com)' \
  '"record already exists": something else uses this name. Look at DNS in the Cloudflare dashboard; re-run with --overwrite-dns only if you are sure the old record is unused. A new name can take a minute to resolve.'

add "Run the tunnel in the foreground" "you, in a second terminal (paste the export line first)" \
  'mkdir -p "$GC_DEPLOY_ROOT/run"
cloudflared tunnel --config "$GC_DEPLOY_ROOT/tunnel/config.yml" --pidfile "$GC_DEPLOY_ROOT/run/cloudflared.pid" run' \
  'test "$(curl -sS -o /dev/null -w "%{http_code}" "https://$GC_PUBLIC_HOST/api/health")" = 200
test "$(curl -sS -o /dev/null -w "%{http_code}" "https://$GC_PUBLIC_HOST/mcp")" = 404
echo "public: /api/health 200, /mcp 404"' \
  'the second terminal logs "Registered tunnel connection"; the check prints "public: /api/health 200, /mcp 404"' \
  'No "Registered tunnel connection": step 3; QUIC errors: stop it, quit, export GC_TUNNEL_PROTOCOL=http2, run the wizard again (step 6 saves it in tunnel.env, step 7 re-renders), start it again. 502: backend down or wrong GC_PORT (step 1). 404 on /api/health: tunnel.env hostname differs from the DNS name. Error 1033: DNS points at another tunnel.' \
  manual

add "Probe the upload size limit through the tunnel" "you" \
  'bash "$GC_APP/deploy/tunnel/probe_limits.sh"' "" \
  'a last line with blocked_by=cloudflare (edge limit) or blocked_by=backend (the 95 MB cap, once D7a1 is merged)' \
  'Paste the output into D7a5. blocked_by=none means 120 MB got through: tell Roy (the backend cap is not active).'

add "Stop the foreground tunnel" "you, in the second terminal" \
  'press Ctrl-C in the terminal that runs cloudflared' \
  'pid=$(cat "$GC_DEPLOY_ROOT/run/cloudflared.pid" 2>/dev/null || true)
if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo "still running: pid $pid"; exit 1; fi
echo "stopped"' \
  '"stopped"' \
  'Still running: press Ctrl-C where it runs. Do not pkill by name; another cloudflared may belong to someone else.' \
  manual

add "Start the tunnel at boot (systemd)" "you (sudo)" \
  'sed -e "s|__GC_USER__|$(id -un)|g" -e "s|__GC_DEPLOY_ROOT__|$GC_DEPLOY_ROOT|g" -e "s|__GC_CLOUDFLARED__|$(command -v cloudflared)|g" "$GC_APP/deploy/tunnel/cloudflared-gc.service.example" | sudo tee /etc/systemd/system/cloudflared-gc.service > /dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now cloudflared-gc.service' \
  'systemctl is-active cloudflared-gc.service
test "$(curl -sS -o /dev/null -w "%{http_code}" "https://$GC_PUBLIC_HOST/api/health")" = 200
echo "service up, public /api/health 200"' \
  '"active", then "service up, public /api/health 200"' \
  'journalctl -u cloudflared-gc.service -n 50. "credentials": the unit user cannot read ~/.cloudflared/<id>.json. Undo: sudo systemctl disable --now cloudflared-gc.service.'

# ---- output helpers -----------------------------------------------------------------------------
indent() { printf '     %s\n' "${1//$'\n'/$'\n'     }"; }

# quoted "$1" with a leading $HOME written as the variable: pastes anywhere, shows no user name
q_home() {
  local h=${HOME%/}
  if [ -n "$h" ] && [ "${1#"$h"/}" != "$1" ]; then
    printf '"$HOME/%s"' "${1#"$h"/}"
  else
    printf '"%s"' "$1"
  fi
}

show() {
  local i=$1
  echo
  echo "== Step $i/$N: ${S_TITLE[i]}   [who: ${S_WHO[i]}]"
  if [ -z "${S_RUN[i]}" ]; then
    echo "   Run: nothing; this step only checks"
  elif [ "${S_FLAGS[i]}" = manual ]; then
    echo "   Run it yourself (the wizard does not):"
    indent "${S_RUN[i]}"
  else
    echo "   Run:"
    indent "${S_RUN[i]}"
  fi
  if [ -n "${S_CHECK[i]}" ]; then
    echo "   Confirm with:"
    indent "${S_CHECK[i]}"
  else
    echo "   Confirm: the command above ends without an error"
  fi
  echo "   Expect: ${S_EXPECT[i]}"
  echo "   If it fails: ${S_HINT[i]}"
}

ask() { # $1 prompt; sets ANSWER to the lower-cased first letter; end of input means quit
  local a
  if ! read -r -p "$1" a; then
    echo
    a=q
  fi
  ANSWER=$(printf '%s' "$a" | tr '[:upper:]' '[:lower:]' | cut -c1)
}

quit() {
  echo
  echo "wizard: stopped at step $1/$N. Run the wizard again to continue; finished steps it can detect are skipped."
  exit 1
}

# ---- header -------------------------------------------------------------------------------------
host_shown=${GC_PUBLIC_HOST:-<your API hostname, e.g. gc.example.com>}
if [ "$DRY" = 1 ]; then
  echo "GroundedCoach Cloudflare Tunnel setup ($N steps). DRY RUN: nothing below is executed."
else
  echo "GroundedCoach Cloudflare Tunnel setup ($N steps)."
  if [ "$(id -u)" = 0 ]; then
    echo "wizard: run this as your normal user, not root; steps that need root call sudo." >&2
    exit 2
  fi
  if [ -z "$GC_PUBLIC_HOST" ]; then
    read -r -p "Public hostname for the API (e.g. gc.example.com): " GC_PUBLIC_HOST || exit 1
  fi
  GC_PUBLIC_HOST=$(printf '%s' "$GC_PUBLIC_HOST" | tr '[:upper:]' '[:lower:]')
  host_re='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$'  # as in render.sh
  [[ $GC_PUBLIC_HOST =~ $host_re ]] || { echo "wizard: not a plain hostname: '$GC_PUBLIC_HOST'" >&2; exit 2; }
  case ".$GC_PUBLIC_HOST" in # documentation and reserved names (RFC 2606, 6761)
    *.example.com | *.example.net | *.example.org | *.example | *.invalid | *.test | *.localhost)
      echo "wizard: '$GC_PUBLIC_HOST' is a placeholder (left over from the README or a test?)." >&2
      echo "        Set GC_PUBLIC_HOST to the real API hostname, or unset it to be asked." >&2
      exit 2
      ;;
  esac
  host_shown=$GC_PUBLIC_HOST
  export GC_PUBLIC_HOST
fi
echo "Use the same values in every terminal you open for this (paste this line there first):"
proto_shown=""
[ -z "$GC_TUNNEL_PROTOCOL" ] || proto_shown=" GC_TUNNEL_PROTOCOL=\"$GC_TUNNEL_PROTOCOL\""
echo "  export GC_APP=$(q_home "$GC_APP") GC_DEPLOY_ROOT=$(q_home "$GC_DEPLOY_ROOT") GC_PUBLIC_HOST=\"$host_shown\" GC_TUNNEL_NAME=\"$GC_TUNNEL_NAME\" GC_PORT=\"$GC_PORT\"$proto_shown"
echo "Secrets stay out of the repo, PRs and tickets: ~/.cloudflared/cert.pem and ~/.cloudflared/<tunnel id>.json."

# ---- run ----------------------------------------------------------------------------------------
i=1
SKIPPED=""
while [ "$i" -le "$N" ]; do
  show "$i"
  if [ "$DRY" = 1 ]; then
    i=$((i + 1))
    continue
  fi
  if [ "${S_FLAGS[i]}" = skip_if_ok ] && bash -ec "${S_CHECK[i]}" > /dev/null 2>&1; then
    echo "   -> already done, skipping"
    i=$((i + 1))
    continue
  fi
  while true; do
    rc=0
    if [ -n "${S_RUN[i]}" ] && [ "${S_FLAGS[i]}" = manual ]; then
      ask "   Do it, then press Enter to check (s = skip, q = quit): "
      case "$ANSWER" in q) quit "$i" ;; s) SKIPPED="$SKIPPED $i"; break ;; "" | y) ;; *) continue ;; esac
    elif [ -n "${S_RUN[i]}" ]; then
      ask "   Run it now? (y = run, s = skip, q = quit): "
      case "$ANSWER" in q) quit "$i" ;; s) SKIPPED="$SKIPPED $i"; break ;; y) ;; *) continue ;; esac
      bash -ec "${S_RUN[i]}" || { rc=$?; echo "   -> the command failed (exit $rc)"; }
    fi
    # Check only after a successful command: a failed render must not pass on the old config.yml.
    if [ "$rc" = 0 ] && [ -n "${S_CHECK[i]}" ]; then
      bash -ec "${S_CHECK[i]}" || rc=$?
    fi
    if [ "$rc" = 0 ]; then
      echo "   -> OK"
      break
    fi
    echo "   -> not confirmed. ${S_HINT[i]}"
    ask "   r = retry, s = skip, q = quit: "
    case "$ANSWER" in
      q) quit "$i" ;;
      s) SKIPPED="$SKIPPED $i"; break ;;
    esac
  done
  i=$((i + 1))
done

echo
if [ "$DRY" = 1 ]; then
  echo "Dry run done: nothing was executed."
elif [ -n "$SKIPPED" ]; then
  echo "Reached the end, but you skipped step(s):$SKIPPED. Run the wizard again for those."
else
  echo "All steps done. Next (D7a5): reboot the Pi, then open https://$GC_PUBLIC_HOST/api/health from a phone on mobile data."
fi
