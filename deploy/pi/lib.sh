# shellcheck shell=bash
# Shared helpers for deploy/pi/*.sh. Sourced, never run. Must work in bash 3.2 (macOS /bin/bash).
# push.sh also pipes this file (followed by probe_deps.sh) into `bash -s` on the target.

# shellcheck disable=SC2088 # a literal ~, expanded by gc_resolve_root against the target's home
GC_DEFAULT_ROOT='~/fitness_coach/gc-final'
GC_ROOT_RULE='refuse: deploy root must be under ~/fitness_coach'

# gc_resolve_root <raw> [home]: print the absolute deploy root, or print GC_ROOT_RULE on stderr and
# return 2. <raw> empty = GC_DEFAULT_ROOT. A leading ~ is expanded against [home] (default $HOME;
# push.sh passes the target's home). Allowed: strictly below <home>/fitness_coach/, with no ".",
# ".." or empty path component, and only letters, digits and . _ - / (no spaces or quotes: the
# root ends up in command lines sent over ssh). The check is on the path string only.
gc_resolve_root() {
  local raw="${1:-}" home="${2:-$HOME}" root
  while [ "${home%/}" != "$home" ]; do home="${home%/}"; done
  [ -n "$raw" ] || raw="$GC_DEFAULT_ROOT"
  # shellcheck disable=SC2088 # matching a literal ~ on purpose
  case "$raw" in
    "~") root="$home" ;;
    "~/"*) root="$home/${raw#"~/"}" ;;
    *) root="$raw" ;;
  esac
  while [ "${root%/}" != "$root" ]; do root="${root%/}"; done
  case "$root/" in
    */./* | */../* | *//* | *[!A-Za-z0-9._/-]*)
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

# gc_keep_writes_inside <root>: point the per-user cache/config/data dirs and TMPDIR into <root>.
# Libraries write there on import (onnxruntime its device id in ~/.cache/Microsoft, matplotlib a
# font cache), pip and uv unpack into TMPDIR, and nothing may be written outside the deploy root.
# Only sets variables; a script that really runs things creates <root>/.tmp first.
gc_keep_writes_inside() {
  export XDG_CACHE_HOME="$1/.cache" XDG_CONFIG_HOME="$1/.config" \
    XDG_DATA_HOME="$1/.local/share" XDG_STATE_HOME="$1/.local/state" \
    MPLCONFIGDIR="$1/.config/matplotlib" TMPDIR="$1/.tmp"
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

# gc_probe_pins <project dir>: the probe's requirement lines, one per line, taken from uv.lock with
# `uv export` (markers kept, e.g. "numpy==2.5.4 ; python_full_version >= '3.12'"), so pip on the
# target picks the entry for its own Python: the probe tests exactly what install.sh installs.
# A package uv.lock does not have yet gets a fallback pin (mediapipe: the version the 12/10 Pi
# check and ROY-670 used); any other missing package is an error, never an unpinned spec.
# uv: GC_UV, else `uv` on PATH (the dev machine has it; on the target, .uv-venv/bin/uv).
GC_PROBE_NAMES='fastmcp mcp onnxruntime opencv-python-headless numpy aiortc av mediapipe'
gc_probe_pins() {
  local uv="${GC_UV:-uv}" out lines name
  out="$(UV_NO_CACHE=1 "$uv" export --frozen --no-dev --extra live --no-hashes --no-emit-project --no-header \
    --no-annotate --project "$1" 2>&1)" || {
    echo "probe: uv export failed in $1: $out" >&2
    return 1
  }
  for name in $GC_PROBE_NAMES; do
    lines="$(printf '%s\n' "$out" | grep -E "^$name==" || true)"
    if [ -n "$lines" ]; then
      printf '%s\n' "$lines"
    elif [ "$name" = mediapipe ]; then
      echo "mediapipe==1.3.0"
    else
      echo "probe: $name is not in uv.lock" >&2
      return 1
    fi
  done
}
