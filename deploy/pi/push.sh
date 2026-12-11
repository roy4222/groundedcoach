#!/usr/bin/env bash
# Run on the dev machine: pack HEAD, unpack it on the target as $GC_DEPLOY_ROOT/app, then run that
# copy's deploy/pi/install.sh there. Only committed code is sent (git archive HEAD).
#   GC_PI_SSH=<user>@<host> bash deploy/pi/push.sh               push + install
#   GC_PI_SSH=<user>@<host> bash deploy/pi/push.sh --probe-only  dependency probe only
#                                         (deploy/pi/probe_deps.sh over ssh; app/ is not touched)
#   GC_PI_SSH=local bash deploy/pi/push.sh                      same steps on this machine, no ssh
# Env: GC_PI_SSH (required; keep the value in your shell, never in the repo); GC_DEPLOY_ROOT (path
#   on the target; quote a leading ~ so the local shell does not expand it); GC_DEPLOY_EXTRAS,
#   GC_DEPLOY_PYTHON, GC_DEPLOY_UV_VERSION, GC_PROBE_KEEP (passed on to the target);
#   GC_SSH (ssh command, default "ssh -o BatchMode=yes -o ConnectTimeout=15");
#   GC_PUSH_INSTALL_ARGS (extra install.sh arguments, e.g. --dry-run).
# Nothing on the target is deleted: the previous app/ is renamed to app.bak-<UTC time>.
# The target needs bash, tar and python3.
# Exit: 0 ok; 2 usage or refused root; otherwise the exit code of the failing target step
#   (ssh itself fails with 255).
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
# shellcheck source=deploy/pi/lib.sh
. "$HERE/lib.sh"

MODE=install
for a in "$@"; do
  case "$a" in
    --probe-only) MODE=probe ;;
    -h | --help)
      awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "$0"
      exit 0
      ;;
    *)
      echo "push: unknown argument $a" >&2
      exit 2
      ;;
  esac
done
[ -n "${GC_PI_SSH:-}" ] || {
  echo "push: set GC_PI_SSH=<user>@<host> (or GC_PI_SSH=local for this machine)" >&2
  exit 2
}
read -r -a SSH_CMD <<<"${GC_SSH:-ssh -o BatchMode=yes -o ConnectTimeout=15}"

remote() { # run one command line on the target; never echo GC_PI_SSH (it would land in logs)
  if [ "$GC_PI_SSH" = local ]; then
    bash -c "$1"
  else
    "${SSH_CMD[@]}" "$GC_PI_SSH" "$1"
  fi
}

# shellcheck disable=SC2016 # $HOME must expand on the target, not here
TARGET_HOME="$(remote 'printf %s "$HOME"' </dev/null)" || {
  rc=$?
  echo "push: cannot reach the target in GC_PI_SSH (rc=$rc)" >&2
  exit "$rc"
}
ROOT="$(gc_resolve_root "${GC_DEPLOY_ROOT:-}" "$TARGET_HOME")" || exit 2
SHA="$(git -C "$REPO" rev-parse HEAD)" || exit 2
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]; then
  echo "push: warning: uncommitted changes are not sent (only HEAD $SHA)" >&2
fi
R="$(gc_shq "$ROOT")"
show_root="~${ROOT#"$TARGET_HOME"}"

# Settings the target scripts read, passed explicitly (ssh does not forward the environment).
FWD="env GC_DEPLOY_ROOT=$R"
for v in GC_DEPLOY_EXTRAS GC_DEPLOY_PYTHON GC_DEPLOY_UV_VERSION GC_PROBE_KEEP; do
  if [ -n "${!v+x}" ]; then FWD="$FWD $v=$(gc_shq "${!v}")"; fi
done

if [ "$MODE" = probe ]; then
  PINS="$(gc_probe_pins "$REPO")" || {
    echo "push: cannot read the probe pins from uv.lock (uv export)" >&2
    exit 2
  }
  echo "push: probe on the target, root=$show_root commit=$SHA"
  cat "$HERE/lib.sh" "$HERE/probe_deps.sh" |
    remote "$FWD GC_PROBE_COMMIT=$(gc_shq "$SHA") GC_PROBE_PKGS=$(gc_shq "$PINS") bash -s"
  exit $?
fi

# Unpack into a fresh staging dir, then swap it in: no stale files from older commits survive.
# Nothing on the target is ever deleted: the old app/ is renamed to app.bak-<UTC time>, whoever
# made it and whatever was written into it (e.g. a benchmark's raw output). Old copies are the
# owner's to clean up. The marker is touched first, so `find <dir> -newer .install_marker` covers
# this step too.
UNPACK="$(
  cat <<EOF
set -e
mkdir -p $R
touch $R/.install_marker
T=\$(mktemp -d $R/.incoming.XXXXXX)
tar -x -m -f - -C "\$T"
printf '%s\n' $(gc_shq "$SHA") >"\$T/.gc_commit"
if [ -e $R/app ]; then
  base=$R/app.bak-\$(date -u +%Y%m%dT%H%M%SZ)
  B=\$base
  n=0
  while [ -e "\$B" ]; do n=\$((n + 1)); B="\$base-\$n"; done
  if [ -f $R/app/.gc_commit ]; then
    w=\$(find $R/app -type f -newer $R/app/.gc_commit -not -path '*/__pycache__/*' | wc -l | tr -d ' ')
    why="commit \$(head -c 12 $R/app/.gc_commit), \$w file(s) written after that push"
  else
    why="not made by push.sh"
  fi
  mv $R/app "\$B"
  echo "push: kept the old app/ as ~/\${B#"\$HOME"/} (\$why)"
fi
mv "\$T" $R/app
EOF
)"
echo "push: unpack HEAD $SHA into $show_root/app"
UNPACKED="$(git -C "$REPO" archive --format=tar HEAD | remote "bash -c $(gc_shq "$UNPACK")")" || {
  rc=$?
  echo "push: FAIL: unpack on the target (rc=$rc); app/ is unchanged" >&2
  exit "$rc"
}
[ -z "$UNPACKED" ] || echo "$UNPACKED"
echo "push: install on the target"
remote "$FWD GC_PUSH_MARKER=1 bash $R/app/deploy/pi/install.sh ${GC_PUSH_INSTALL_ARGS:-}" </dev/null
rc=$?
if [ "$rc" != 0 ]; then
  # app/ already holds the new code; .venv may still match the old one. Say how to go back.
  echo "push: FAIL: install on the target (rc=$rc); app/ has the new code, .venv may not match it" >&2
  bak="$(printf '%s\n' "$UNPACKED" | sed -n 's/^push: kept the old app\/ as \(~\/[^ ]*\) .*/\1/p')"
  if [ -n "$bak" ]; then
    echo "push: the previous app/ is $bak; to go back, on the target:" >&2
    echo "  cd $show_root && mv app app.failed-\$(date -u +%Y%m%dT%H%M%SZ) && mv ${bak##*/} app && bash app/deploy/pi/install.sh" >&2
  fi
fi
exit "$rc"
