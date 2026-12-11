#!/usr/bin/env bash
# Dependency probe: in a throwaway venv under $GC_DEPLOY_ROOT, pip-install the course-locked
# fastmcp/mcp pair together with the native-heavy packages, import each one and print its version.
#   GC_PI_SSH=<user>@<host> bash deploy/pi/push.sh --probe-only   usual way (pipes this file over ssh)
#   bash deploy/pi/probe_deps.sh             on the host itself (needs uv: .uv-venv/bin/uv or PATH)
#   bash deploy/pi/probe_deps.sh --dry-run   print the plan only
# Prints the date, commit, `uname -m`, `python3 --version`, one "<module> <version>" line per
# package and "cv2 provided by: ...". `pip install mediapipe` also pulls opencv-contrib-python,
# which owns the same cv2 module as opencv-python-headless; when both are there the probe tries
# "headless only" (uninstall contrib, reinstall headless) and imports everything again.
# Pins: GC_PROBE_PKGS (requirement lines; push.sh fills it from uv.lock with `uv export`, markers
#   kept so pip picks the entry for this host's Python), else `uv export` of the repo around this
#   script. Locked packages are never left unpinned.
# Only the throwaway venv is removed afterwards (GC_PROBE_KEEP=1 keeps it). pip and library caches
# go to $GC_DEPLOY_ROOT/.cache and .config (XDG_* point there), never to ~/.cache.
# Exit: 0 every import works (after the headless-only fix if one was needed); 1 install or import
#   failed; 2 refused root or bad usage.
set -u

probe_main() {
  local here dry=0 a
  for a in "$@"; do
    case "$a" in
      --dry-run) dry=1 ;;
      *)
        echo "probe: unknown argument $a" >&2
        return 2
        ;;
    esac
  done
  if ! declare -F gc_resolve_root >/dev/null; then
    here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    # shellcheck source=deploy/pi/lib.sh
    . "$here/lib.sh"
  fi
  local root py pins commit vpy line
  root="$(gc_resolve_root "${GC_DEPLOY_ROOT:-}")" || return 2
  py="$(gc_pick_python)" || return 1
  pins="${GC_PROBE_PKGS:-}"
  if [ -z "$pins" ]; then
    [ -n "${here:-}" ] && [ -f "$here/../../uv.lock" ] || {
      echo "probe: no GC_PROBE_PKGS and no uv.lock next to this script" >&2
      return 2
    }
    [ -n "${GC_UV:-}" ] || [ ! -x "$root/.uv-venv/bin/uv" ] || GC_UV="$root/.uv-venv/bin/uv"
    pins="$(gc_probe_pins "$here/../..")" || return 2
  fi
  gc_keep_writes_inside "$root"
  commit="${GC_PROBE_COMMIT:-}"
  if [ -z "$commit" ] && [ -n "${here:-}" ]; then
    commit="$(git -C "$here" rev-parse HEAD 2>/dev/null || echo unknown)"
  fi

  echo "probe: date $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "probe: commit ${commit:-unknown}"
  echo "probe: uname -m $(uname -m)"
  echo "probe: python3 --version $(python3 --version 2>&1)"
  echo "probe: venv python $("$py" --version 2>&1) ($py)"
  gc_tilde "probe: root $root"
  while IFS= read -r line; do echo "probe: pin $line"; done <<<"$pins"
  if [ "$dry" = 1 ]; then
    gc_tilde "+ mkdir -p $root; mktemp -d $root/.probe-venv.XXXXXX"
    echo "+ $py -m venv <that dir>; <that dir>/bin/python -m pip install -r <the pins above>"
    echo "+ import fastmcp mcp onnxruntime cv2 numpy aiortc av mediapipe; print versions and cv2 owners"
    echo "probe: dry-run only; nothing was created"
    return 0
  fi

  mkdir -p "$root" "$TMPDIR" || return 1
  PROBE_VENV="$(mktemp -d "$root/.probe-venv.XXXXXX")" || return 1
  if [ "${GC_PROBE_KEEP:-}" != 1 ]; then
    trap 'rm -rf -- "$PROBE_VENV"' EXIT # only the dir this run just created
  fi
  vpy="$PROBE_VENV/bin/python"
  export PIP_CACHE_DIR="$root/.cache/pip" PIP_DISABLE_PIP_VERSION_CHECK=1
  "$py" -m venv "$PROBE_VENV" || {
    echo "probe: FAIL: python -m venv (Debian needs python3-venv)" >&2
    return 1
  }
  printf '%s\n' "$pins" >"$PROBE_VENV/probe-requirements.txt"
  "$vpy" -m pip install --quiet -r "$PROBE_VENV/probe-requirements.txt" || {
    echo "probe: FAIL: pip install (error above; the course-locked pins are never loosened)" >&2
    return 1
  }
  probe_imports "$vpy"
  local rc=$?
  if [ "$rc" = 3 ]; then
    echo "probe: cv2 is owned by two distributions; trying headless only"
    local headless
    headless="$(printf '%s\n' "$pins" | grep '^opencv-python-headless' | head -n 1)"
    [ -n "$headless" ] || headless=opencv-python-headless
    if ! "$vpy" -m pip uninstall --quiet -y opencv-contrib-python ||
      ! "$vpy" -m pip install --quiet --force-reinstall --no-deps "$headless"; then
      echo "probe: FAIL: could not switch to headless only" >&2
      return 1
    fi
    probe_imports "$vpy"
    rc=$?
    [ "$rc" = 0 ] && echo "probe: OK with headless only (opencv-contrib-python removed)"
  elif [ "$rc" = 0 ]; then
    echo "probe: OK"
  fi
  [ "$rc" = 0 ] || echo "probe: FAIL (rc=$rc)" >&2
  [ "$rc" = 0 ] && return 0 || return 1
}

# probe_imports <python>: 0 all import; 1 an import failed; 3 cv2 has two owners (imports may
# or may not have worked; the caller retries with headless only).
probe_imports() {
  "$1" - <<'PY'
import importlib
import importlib.metadata as md
import sys

MODULES = [("fastmcp", "fastmcp"), ("mcp", "mcp"), ("onnxruntime", "onnxruntime"),
           ("cv2", "opencv-python-headless"), ("numpy", "numpy"), ("aiortc", "aiortc"),
           ("av", "av"), ("mediapipe", "mediapipe")]
bad = 0
for mod, dist in MODULES:
    try:
        m = importlib.import_module(mod)
        if mod == "mediapipe":  # loads the native task library, not just the Python shim
            from mediapipe.tasks.python import vision  # noqa: F401
    except Exception as e:  # noqa: BLE001 - report every failure
        print(f"{mod} IMPORT FAILED {type(e).__name__}: {e}")
        bad += 1
        continue
    try:
        version = md.version(dist)
    except md.PackageNotFoundError:
        version = getattr(m, "__version__", "?")
    extra = f" (module {m.__version__})" if mod == "cv2" else ""
    print(f"{mod} {version}{extra}")
owners = sorted(set(md.packages_distributions().get("cv2", [])))
print("cv2 provided by: " + (", ".join(owners) or "?"))
# Two owners first: the GUI build that won the cv2 folder is the usual cause of an import failure.
sys.exit(3 if len(owners) > 1 else 1 if bad else 0)
PY
}

probe_main "$@" </dev/null
exit $?
