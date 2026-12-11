# shellcheck shell=bash
# Shared helpers for deploy/pi/*.sh. Sourced, never run. Must work in bash 3.2 (macOS /bin/bash).
# push.sh also pipes this file (followed by probe_deps.sh) into `bash -s` on the target.

# shellcheck disable=SC2088 # a literal ~, expanded by gc_resolve_root against the target's home
GC_DEFAULT_ROOT='~/fitness_coach/gc-final'
GC_ROOT_RULE='refuse: deploy root must be under ~/fitness_coach'

# gc_resolve_root <raw> [home]: print the absolute deploy root, or print GC_ROOT_RULE on stderr and
# return 2. <raw> empty = GC_DEFAULT_ROOT. A leading ~ is expanded against [home] (default $HOME;
# push.sh passes the target's home). Allowed: strictly below <home>/fitness_coach/, with no ".",
# ".." or empty path component. The check is on the path string only.
gc_resolve_root() {
  local raw="${1:-}" home="${2:-$HOME}" root
  [ -n "$raw" ] || raw="$GC_DEFAULT_ROOT"
  # shellcheck disable=SC2088 # matching a literal ~ on purpose
  case "$raw" in
    "~") root="$home" ;;
    "~/"*) root="$home/${raw#"~/"}" ;;
    *) root="$raw" ;;
  esac
  while [ "${root%/}" != "$root" ]; do root="${root%/}"; done
  case "$root/" in
    */./* | */../* | *//*)
      echo "$GC_ROOT_RULE" >&2
      return 2
      ;;
  esac
  case "$root" in
    "$home"/fitness_coach/?*) printf '%s\n' "$root" ;;
    *)
      echo "$GC_ROOT_RULE" >&2
      return 2
      ;;
  esac
}

# gc_keep_writes_inside <root>: point the per-user cache/config/data dirs into <root>. Libraries
# write there on import (onnxruntime its device id in ~/.cache/Microsoft, matplotlib a font cache),
# and nothing may be written outside the deploy root.
gc_keep_writes_inside() {
  export XDG_CACHE_HOME="$1/.cache" XDG_CONFIG_HOME="$1/.config" \
    XDG_DATA_HOME="$1/.local/share" XDG_STATE_HOME="$1/.local/state" \
    MPLCONFIGDIR="$1/.config/matplotlib"
}

# gc_tilde <text>: replace this host's $HOME with ~ (output may be pasted into a PR; no user names).
gc_tilde() {
  local t='~'
  printf '%s\n' "${1//"$HOME"/$t}"
}

# gc_shq <word>: quote one word for a POSIX shell command line (used to build ssh command strings).
gc_shq() {
  local q="'" s
  s=${1//$q/$q\\$q$q}
  printf "'%s'" "$s"
}

# gc_pick_python: print the interpreter to use (GC_DEPLOY_PYTHON, else python3.13, else python3).
gc_pick_python() {
  local py="${GC_DEPLOY_PYTHON:-}"
  if [ -z "$py" ]; then
    if command -v python3.13 >/dev/null 2>&1; then py=python3.13; else py=python3; fi
  fi
  command -v "$py" 2>/dev/null || {
    echo "python not found: $py (set GC_DEPLOY_PYTHON)" >&2
    return 1
  }
}

# gc_probe_pins <uv.lock> <python>: pip specs for the dependency probe. Versions come from uv.lock
# so the probe tests what install.sh will install. uv.lock can hold several versions of one package
# (one per Python range); the one for <python>'s X.Y is taken. A package uv.lock does not have yet
# gets the fallback pin below (mediapipe: the version the 12/10 Pi check and ROY-670 used).
gc_probe_pins() {
  "$2" - "$1" <<'PY'
import sys
import tomllib

FALLBACK = {"mediapipe": "1.3.0"}
WANT = ["fastmcp", "mcp", "onnxruntime", "opencv-python-headless", "numpy", "aiortc", "av",
        "mediapipe"]
here = "python_full_version == '%d.%d.*'" % sys.version_info[:2]
with open(sys.argv[1], "rb") as f:
    packages = tomllib.load(f).get("package", [])
lock = {}
for p in packages:
    markers = p.get("resolution-markers")
    if not markers or any(here in m for m in markers):
        lock[p["name"]] = p.get("version")
specs = []
for name in WANT:
    version = lock.get(name) or FALLBACK.get(name)
    specs.append(f"{name}=={version}" if version else name)
print(" ".join(specs))
PY
}
