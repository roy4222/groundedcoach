#!/usr/bin/env bash
# Install or update the GroundedCoach backend on THIS host (the Pi 5, or the Mac mini fallback).
#   bash deploy/pi/install.sh            install the code this script belongs to
#   bash deploy/pi/install.sh --dry-run  print the commands only; creates and changes nothing
# Usually run by deploy/pi/push.sh, right after it unpacked HEAD into $GC_DEPLOY_ROOT/app.
#
# Everything goes under $GC_DEPLOY_ROOT (default ~/fitness_coach/gc-final). A root that is not
# below ~/fitness_coach/ is refused with exit 2, before anything else happens.
#   .install_marker  touched first; `find <other dir> -newer .install_marker` shows what changed
#   .uv-venv/        a venv that only holds uv (pip install uv==GC_DEPLOY_UV_VERSION); no system uv
#   .venv/           the product venv (UV_PROJECT_ENVIRONMENT), outside app/ so a re-push keeps it
#   .cache/ .config/ .tmp/  uv, pip and library caches and temp files (XDG_*, TMPDIR point
#                    here), so nothing is written outside the root
# Env: GC_DEPLOY_ROOT; GC_DEPLOY_EXTRAS (comma list of optional extras, default "live"; one that
#   pyproject.toml does not have is skipped with a warning; set it empty for none);
#   GC_DEPLOY_PYTHON (default python3.13, else python3; must match .python-version);
#   GC_DEPLOY_UV_VERSION (default below).
# Never: sudo, system packages, systemd, downloading a Python (UV_PYTHON_DOWNLOADS=never), changing
#   uv.lock (`uv sync --locked` fails when uv.lock and pyproject.toml disagree).
# Exit: 0 installed (last line "install: OK commit=<sha>"); 1 a step failed (named on stderr);
#   2 refused or bad usage.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$(cd "$HERE/../.." && pwd)"
# shellcheck source=deploy/pi/lib.sh
. "$HERE/lib.sh"

UV_VERSION="${GC_DEPLOY_UV_VERSION:-0.10.3}"
DRY=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    -h | --help)
      awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "$0"
      exit 0
      ;;
    *)
      echo "install: unknown argument $a" >&2
      exit 2
      ;;
  esac
done

ROOT="$(gc_resolve_root "${GC_DEPLOY_ROOT:-}")" || exit 2
gc_keep_writes_inside "$ROOT"

say() { gc_tilde "install: $*"; }
die() {
  gc_tilde "install: FAIL: $*" >&2
  exit 1
}
run() { # run a command, or in --dry-run only print it
  if [ "$DRY" = 1 ]; then
    local line
    line="$(printf ' %q' "$@")"
    gc_tilde "+$line"
    return 0
  fi
  "$@"
}

PY="$(gc_pick_python)" || die "no python"
PY_VER="$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')" || die "$PY does not run"
WANT_PY="$(tr -d '[:space:]' <"$APP/.python-version" 2>/dev/null)"
if [ -n "$WANT_PY" ]; then
  case "$PY_VER" in
    "$WANT_PY" | "$WANT_PY".*) ;;
    *) die "python $PY_VER at $PY, need $WANT_PY (.python-version); set GC_DEPLOY_PYTHON" ;;
  esac
fi

if [ -f "$APP/.gc_commit" ]; then
  COMMIT="$(head -n 1 "$APP/.gc_commit")"
elif git -C "$APP" rev-parse HEAD >/dev/null 2>&1; then
  COMMIT="$(git -C "$APP" rev-parse HEAD)"
else
  COMMIT=unknown
fi

# Optional extras: keep the ones pyproject.toml declares, warn about the rest.
KNOWN_EXTRAS="$("$PY" - "$APP/pyproject.toml" <<'PY'
import sys
import tomllib

with open(sys.argv[1], "rb") as f:
    print(" ".join(tomllib.load(f).get("project", {}).get("optional-dependencies", {})))
PY
)" || die "cannot read $APP/pyproject.toml"
EXTRA_ARGS=()
IFS=',' read -r -a REQUESTED <<<"${GC_DEPLOY_EXTRAS-live}"
for e in ${REQUESTED[@]+"${REQUESTED[@]}"}; do
  e="${e// /}"
  [ -n "$e" ] || continue
  case " $KNOWN_EXTRAS " in
    *" $e "*) EXTRA_ARGS+=(--extra "$e") ;;
    *) echo "install: warning: extra '$e' is not in pyproject.toml; skipped" >&2 ;;
  esac
done

say "root=$ROOT app=$APP commit=$COMMIT"
say "python=$PY ($PY_VER) uv=$UV_VERSION extras=${EXTRA_ARGS[*]+${EXTRA_ARGS[*]}} host=$(uname -sm)"

run mkdir -p "$ROOT" "$TMPDIR" || die "mkdir $ROOT"
# push.sh already touched the marker before it unpacked app/, so that step is covered too.
[ "${GC_PUSH_MARKER:-}" = 1 ] || run touch "$ROOT/.install_marker" || die "touch marker"

UV="$ROOT/.uv-venv/bin/uv"
if [ -x "$UV" ] && [ "$("$UV" --version 2>/dev/null | awk '{print $2}')" = "$UV_VERSION" ]; then
  say "uv $UV_VERSION already in $ROOT/.uv-venv"
else
  if [ ! -x "$ROOT/.uv-venv/bin/python" ]; then
    run "$PY" -m venv "$ROOT/.uv-venv" ||
      die "python -m venv failed (Debian needs the python3-venv package; this script never installs system packages)"
  fi
  run env PIP_CACHE_DIR="$ROOT/.cache/pip" PIP_DISABLE_PIP_VERSION_CHECK=1 \
    "$ROOT/.uv-venv/bin/python" -m pip install --quiet "uv==$UV_VERSION" ||
    die "pip install uv==$UV_VERSION failed (fallback: deploy/pi/INSTALL.md, 'If uv cannot be installed')"
fi

run env UV_PROJECT_ENVIRONMENT="$ROOT/.venv" UV_CACHE_DIR="$ROOT/.cache/uv" UV_PYTHON_DOWNLOADS=never \
  "$UV" sync --locked --no-dev --python "$PY" --project "$APP" ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"} ||
  die "uv sync --locked (uv.lock is never loosened here; fix it on the dev machine)"

if [ "$DRY" = 1 ]; then
  gc_tilde "+ $ROOT/.venv/bin/gc --help"
  gc_tilde "+ $ROOT/.venv/bin/python <import check: fastmcp 4.0.3, mcp 2.2.0, onnxruntime, cv2, ...>"
  say "dry-run only; nothing was created or changed"
  exit 0
fi

"$ROOT/.venv/bin/gc" --help >/dev/null || die "$ROOT/.venv/bin/gc --help"
# Import check: required packages must import; extras-only ones may be absent, never broken.
"$ROOT/.venv/bin/python" - <<'PY' || die "import check"
import importlib
import importlib.metadata as md
import sys

REQUIRED = [("groundedcoach", "groundedcoach"), ("fastmcp", "fastmcp"), ("mcp", "mcp"),
            ("onnxruntime", "onnxruntime"), ("cv2", "opencv-python-headless"), ("numpy", "numpy")]
OPTIONAL = [("aiortc", "aiortc"), ("av", "av"), ("mediapipe", "mediapipe")]
COURSE_LOCK = {"fastmcp": "4.0.3", "mcp": "2.2.0"}
bad = 0
for mod, dist in REQUIRED + OPTIONAL:
    try:
        version = md.version(dist)
    except md.PackageNotFoundError:
        version = None
    if version is None and (mod, dist) in OPTIONAL:
        print(f"installed: {mod} not installed (optional)")
        continue
    try:
        importlib.import_module(mod)
    except Exception as e:  # noqa: BLE001 - report every broken import, not just the first
        print(f"installed: {mod} IMPORT FAILED {type(e).__name__}: {e}")
        bad += 1
        continue
    if mod in COURSE_LOCK and version != COURSE_LOCK[mod]:
        print(f"installed: {mod} {version} but the course lock is {COURSE_LOCK[mod]}")
        bad += 1
        continue
    print(f"installed: {mod} {version}")
owners = sorted(set(md.packages_distributions().get("cv2", [])))
print("installed: cv2 provided by: " + (", ".join(owners) or "?"))
sys.exit(1 if bad else 0)
PY

say "OK commit=$COMMIT"
