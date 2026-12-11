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
# The previous app/ is kept as app.prev/ (one generation). The target needs bash, tar and python3.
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
  PINS="$(gc_probe_pins "$REPO/uv.lock" "$(gc_pick_python)")" || {
    echo "push: cannot read pins from uv.lock" >&2
    exit 2
  }
  echo "push: probe on the target, root=$show_root commit=$SHA"
  cat "$HERE/lib.sh" "$HERE/probe_deps.sh" |
    remote "$FWD GC_PROBE_COMMIT=$(gc_shq "$SHA") GC_PROBE_PKGS=$(gc_shq "$PINS") bash -s"
  exit $?
fi

# Unpack into a fresh staging dir, then swap it in: no stale files from older commits survive.
# app/ and app.prev/ are only moved or deleted when push.sh made them (they hold .gc_commit) and
# nobody wrote files into them since (e.g. a benchmark's raw output); otherwise the push stops and
# touches nothing.
# The marker is touched before writing, so `find <dir> -newer .install_marker` covers this step.
UNPACK="$(
  cat <<EOF
set -e
for d in $R/app $R/app.prev; do
  [ -e "\$d" ] || continue
  show="~/\${d#"\$HOME"/}"
  if [ ! -f "\$d/.gc_commit" ]; then
    echo "push: refuse: \$show was not made by push.sh (no .gc_commit); move it away first" >&2
    exit 2
  fi
  new=\$(find "\$d" -type f -newer "\$d/.gc_commit" -not -path '*/__pycache__/*' | head -n 5)
  if [ -n "\$new" ]; then
    echo "push: refuse: files were written into \$show after it was pushed (output someone may need):" >&2
    printf '%s\n' "\$new" | sed "s|^\$HOME/|  ~/|" >&2
    echo "push: copy them out of \$show and remove them, then push again" >&2
    exit 2
  fi
done
mkdir -p $R
touch $R/.install_marker
rm -rf $R/.incoming.*
T=\$(mktemp -d $R/.incoming.XXXXXX)
tar -x -f - -C "\$T"
printf '%s\n' $(gc_shq "$SHA") >"\$T/.gc_commit"
rm -rf $R/app.prev
if [ -d $R/app ]; then mv $R/app $R/app.prev; fi
mv "\$T" $R/app
EOF
)"
echo "push: unpack HEAD $SHA into $show_root/app"
git -C "$REPO" archive --format=tar HEAD | remote "bash -c $(gc_shq "$UNPACK")" || {
  rc=$?
  echo "push: FAIL: unpack on the target (rc=$rc)" >&2
  exit "$rc"
}
echo "push: install on the target"
remote "$FWD GC_PUSH_MARKER=1 bash $R/app/deploy/pi/install.sh ${GC_PUSH_INSTALL_ARGS:-}" </dev/null
