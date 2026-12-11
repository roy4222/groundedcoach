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
  app.bak-<UTC>/   every earlier app/, renamed at the push that replaced it (never deleted)
  .venv/           product venv (UV_PROJECT_ENVIRONMENT); outside app/, so a re-push keeps it
  .uv-venv/        a venv that only holds uv (pip install uv==0.10.3); no system-wide uv
  .cache/ .config/ uv, pip and library caches: XDG_CACHE_HOME etc. point here, because
                   onnxruntime and matplotlib write on import (nothing goes to ~/.cache)
  .tmp/            TMPDIR for pip and uv while they install (nothing goes to /tmp)
  .probe-venv.*/   the probe's throwaway venv; the probe removes the one it created when it ends
  .incoming.*/     staging for an unpack; left behind only if an unpack failed
```

Later tickets add `env/`, `models/`, `private/`, `runs/`, `data/`, `run/` (see ROY-658).

Nothing on the target is deleted, except the probe's own throwaway venv. `push.sh` renames the old `app/` to `app.bak-<UTC time>`,
whoever made it and whatever was written into it later (a benchmark writing its raw output under
`app/` keeps it), and says so:

```
push: kept the old app/ as ~/fitness_coach/gc-final/app.bak-20261211T040000Z (commit 65e4ceb988da, 0 file(s) written after that push)
```

Old copies (about 4 MB each) and a left-over `.incoming.*` are the owner's to clean up; the scripts
never do. The only thing a script removes is the probe's own throwaway venv, created in the same
run. Files are unpacked with the target's current time (`tar -m`), so a target whose clock is
behind the commit time does not report pushed files as "written after that push".

If `install.sh` fails after the unpack, `app/` already holds the new code while `.venv` may still
match the old one. `push.sh` then names the backup and the commands to go back:

```
push: FAIL: install on the target (rc=1); app/ has the new code, .venv may not match it
push: the previous app/ is ~/fitness_coach/gc-final/app.bak-20261211T040000Z; to go back, on the target:
  cd ~/fitness_coach/gc-final && mv app app.failed-$(date -u +%Y%m%dT%H%M%SZ) && mv app.bak-20261211T040000Z app && bash app/deploy/pi/install.sh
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
| `GC_PROBE_PKGS` | `uv export` of `uv.lock` | the probe's requirement lines (one per line, markers allowed) |
| `GC_PROBE_KEEP` | (empty) | `1` keeps the probe venv |

## What the scripts never do

- No `sudo`, no system packages, no systemd, nothing outside `$GC_DEPLOY_ROOT`.
- No deleting: an old `app/` is renamed, `.uv-venv` is upgraded in place (no `venv --clear`).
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
`numpy`, `aiortc`, `av` and `mediapipe` into a throwaway venv. The versions are the `uv export`
lines of `uv.lock` with their markers (`numpy==2.5.4 ; python_full_version >= '3.12'`), so pip on
the target picks the entry for the target's own Python, the same one `install.sh` gets; a locked
package is never left unpinned. `mediapipe` is `1.3.0` until `uv.lock` has it. The probe then imports each one (for MediaPipe also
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
probe logs are in the PR). On the Pi the X11 libraries exist, so the contrib build imports, but it
is not the version `uv.lock` pins; on a host without them it does not import at all:

| Host | Date | Commit | As pip installs it | Headless only |
|---|---|---|---|---|
| container (Debian 13 aarch64) | 2026-12-11 | d4edf01 | `cv2` and `mediapipe` fail: `libxcb.so.1` missing; `cv2` owned by contrib + headless | all 8 import; `cv2` owned by headless only |
| Pi 5 (Debian 13 aarch64, Python 3.13.5) | 2026-12-11 | 65e4ceb | all 8 import, but `cv2` is the contrib build (module 5.1.0 while headless says 5.0.0.93); owned by contrib + headless | all 8 import; `cv2` module 5.0.0, owned by headless only |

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
