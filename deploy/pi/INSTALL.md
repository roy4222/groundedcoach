# Installing the backend on the Pi 5 (or the Mac mini fallback)

One command from the dev machine packs the committed code, copies it to the target and installs it
into its own venv. The same scripts work on the Pi 5 and on the Mac mini; only environment
variables change.

| Script | Runs on | What it does |
|---|---|---|
| `deploy/pi/push.sh` | dev machine | `git archive HEAD` → target `app/` → runs `install.sh` there |
| `deploy/pi/push.sh --probe-only` | dev machine | runs `probe_deps.sh` on the target; `app/` is not touched |
| `deploy/pi/install.sh [--dry-run]` | target | `.uv-venv` (uv only) → `.venv` synced from `uv.lock` → import check |
| `deploy/pi/probe_deps.sh [--dry-run]` | target | throwaway venv, pip-installs the locked set, imports and prints versions |
| `deploy/pi/lib.sh` | (sourced) | root check, quoting, pin lookup shared by the scripts above |

## Quick start

```bash
export GC_PI_SSH='<user>@<host>'          # keep it in your shell; never commit it
bash deploy/pi/push.sh --probe-only       # 1. can the locked set install and import on the target?
bash deploy/pi/push.sh                    # 2. install; last line: install: OK commit=<sha>
ssh "$GC_PI_SSH" '~/fitness_coach/gc-final/.venv/bin/gc --help'
```

Only committed code is sent. With uncommitted changes `push.sh` warns and sends `HEAD` anyway.

## Layout on the target

Everything stays under `$GC_DEPLOY_ROOT` (default `~/fitness_coach/gc-final`). A root that is not
below `~/fitness_coach/` is refused with exit 2 before anything runs:

```
$ GC_DEPLOY_ROOT=~/pinto_bench bash deploy/pi/install.sh --dry-run
refuse: deploy root must be under ~/fitness_coach        (exit 2)
```

```
~/fitness_coach/gc-final/
  .install_marker  touched before anything else is written (see "Proving nothing else changed")
  app/             the code (git archive of HEAD) + .gc_commit; replaced on every push
  app.prev/        the previous app/ (one generation)
  .venv/           product venv (UV_PROJECT_ENVIRONMENT); outside app/, so a re-push keeps it
  .uv-venv/        a venv that only holds uv (pip install uv==0.10.3); no system-wide uv
  .cache/ .config/ uv, pip and library caches: XDG_CACHE_HOME etc. point here, because
                   onnxruntime and matplotlib write on import (nothing goes to ~/.cache)
  .probe-venv.*/   the probe's throwaway venv; removed when the probe ends
```

Later tickets add `env/`, `models/`, `private/`, `runs/`, `data/`, `run/` (see ROY-658).

`push.sh` only moves or deletes an `app/` or `app.prev/` that it made itself (it holds
`.gc_commit`). If something else sits there, for example a copy someone unpacked by hand, the push
stops with exit 2 and leaves it alone:

```
push: refuse: ~/fitness_coach/gc-final/app was not made by push.sh (no .gc_commit); move it away first
```

onnxruntime writes a device id to `$XDG_CACHE_HOME/Microsoft/` on import and matplotlib a font
cache. The scripts point `XDG_CACHE_HOME`, `XDG_CONFIG_HOME` and friends into the root, so they stay
inside it. Running `.venv/bin/gc` by hand without those variables creates `~/.cache/Microsoft/`
(once); export `XDG_CACHE_HOME=~/fitness_coach/gc-final/.cache` first to avoid it.

## Environment variables

Set them in the shell that runs the script (the scripts do not read `.env`; list in
`env.d/X4a.env`).

| Variable | Default | Meaning |
|---|---|---|
| `GC_PI_SSH` | (required for `push.sh`) | `<user>@<host>` of the target, or `local` for this machine |
| `GC_SSH` | `ssh -o BatchMode=yes -o ConnectTimeout=15` | the ssh command |
| `GC_DEPLOY_ROOT` | `~/fitness_coach/gc-final` | root on the target; quote a leading `~` when calling `push.sh` |
| `GC_DEPLOY_EXTRAS` | `live` | optional extras, comma list; unknown ones are skipped with a warning; empty = none |
| `GC_DEPLOY_PYTHON` | `python3.13`, else `python3` | must match `.python-version` (3.13) |
| `GC_DEPLOY_UV_VERSION` | `0.10.3` | uv version put into `.uv-venv` |
| `GC_PUSH_INSTALL_ARGS` | (empty) | extra `install.sh` arguments, e.g. `--dry-run` |
| `GC_PROBE_PKGS` | pins from `uv.lock` | the probe's pip specs |
| `GC_PROBE_KEEP` | (empty) | `1` keeps the probe venv |

## What the scripts never do

- No `sudo`, no system packages, no systemd, nothing outside `$GC_DEPLOY_ROOT`.
- No Python downloads (`UV_PYTHON_DOWNLOADS=never`): a wrong Python fails instead.
- No version loosening: `uv sync --locked` fails when `uv.lock` and `pyproject.toml` disagree.
  The course pins `fastmcp==4.0.3` and `mcp==2.2.0` are checked again after the install.

## Proving nothing else changed

`.install_marker` is touched first (by `push.sh` before it unpacks, or by `install.sh` when run on
its own). Any file in another folder that is newer than it was written during the install:

```bash
ssh "$GC_PI_SSH" 'find ~/pinto_bench -newer ~/fitness_coach/gc-final/.install_marker | wc -l'   # 0
```

## The dependency probe

`push.sh --probe-only` pip-installs `fastmcp`, `mcp`, `onnxruntime`, `opencv-python-headless`,
`numpy`, `aiortc`, `av` (versions from `uv.lock` for the target's Python) and `mediapipe`
(`1.3.0` until `uv.lock` has it) into a throwaway venv, imports each one (for MediaPipe also
`mediapipe.tasks.python.vision`, which loads the native library) and prints:
date, commit, `uname -m`, `python3 --version`, one `<module> <version>` line per package and
`cv2 provided by: ...`.

### OpenCV and MediaPipe

`pip install mediapipe` also installs `opencv-contrib-python`. It owns the same `cv2` folder as
`opencv-python-headless`, and whichever is unpacked last wins. The contrib build links against
X11 libraries, so on a host without them `import cv2` (and therefore `import mediapipe`) fails.

What to do, in the order the ticket asks for:

1. **Headless only** (works): uninstall `opencv-contrib-python` and reinstall
   `opencv-python-headless`. The probe does this automatically when it sees two owners.
2. MediaPipe as an optional extra: not needed, option 1 works.
3. MediaPipe in its own venv: not needed.

For the product install this is handled in `uv.lock`, not by hand: uv installs exactly what the
lock lists, and ROY-670 adds MediaPipe with `opencv-contrib-python` excluded from the lock.

Results (container = Debian 13 aarch64 image, Python 3.13.5, no X11 libraries, no uv; the
probe log is in the PR):

| Host | Date | Commit | As pip installs it | Headless only |
|---|---|---|---|---|
| container (Debian 13 aarch64) | 2026-12-11 | d4edf01 | `cv2` and `mediapipe` fail: `libxcb.so.1` missing; `cv2` owned by contrib + headless | all 8 import; `cv2` owned by headless only |
| Pi 5 | TBD | TBD | TBD | TBD |

### If the locked pair fails

If `fastmcp==4.0.3` + `mcp==2.2.0` do not install or import: keep the error text, stop and hand it
back. Do not loosen the pins; they are a course requirement.

### If uv cannot be installed

`install.sh` puts uv into `.uv-venv` with pip. If that fails on a host, install from an exported
requirements file instead (same versions, no uv on the target):

```bash
# dev machine
uv export --frozen --no-dev --extra live --no-emit-project --no-hashes > /tmp/gc-req.txt
scp /tmp/gc-req.txt "$GC_PI_SSH":fitness_coach/gc-final/requirements.txt
# target
cd ~/fitness_coach/gc-final
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install --no-deps -e app
```

## Mac mini fallback

Same scripts, run on the Mac mini itself:

```bash
GC_PI_SSH=local bash deploy/pi/push.sh
```

Use Homebrew's `python3.13` (the default pick). Homebrew's Python 3.12 builds a broken venv and
does not match `.python-version` anyway, so `install.sh` refuses it.

## Replaces

The midterm `scripts/pi_setup.sh` (not migrated). It hard-coded a LAN address and an account,
went through a relay host, said Python 3.13.5 could not install fastmcp (never measured; the probe
above installs it), and installed into a venv shared with other projects.
