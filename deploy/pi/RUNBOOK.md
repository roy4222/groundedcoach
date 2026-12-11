# Running the backend on the Pi 5 (or the Mac mini fallback)

Install first (`deploy/pi/INSTALL.md`). Then start, check and stop it with one command each. The
backend listens on `127.0.0.1` only; the way in from outside is a separate ticket (D7a4, D7a5).

```bash
ssh "$GC_PI_SSH" 'bash ~/fitness_coach/gc-final/app/deploy/pi/start.sh'    # started pid=<n> url=...
ssh "$GC_PI_SSH" 'bash ~/fitness_coach/gc-final/app/deploy/pi/status.sh'   # running pid=<n> ... health=200
ssh "$GC_PI_SSH" 'cd ~/fitness_coach/gc-final/app && scripts/health --url http://127.0.0.1:8080'
ssh "$GC_PI_SSH" 'bash ~/fitness_coach/gc-final/app/deploy/pi/stop.sh'     # stopped pid=<n>
```

| Script | Exit codes |
|---|---|
| `start.sh` | 0 started or already running; 1 failed (port taken, not installed, died, no health, another `start.sh` running); 2 bad root, bad argument or bad `GC_START_TIMEOUT`; 3 managed by systemd |
| `status.sh` | 0 running and health 200 (also under systemd); 1 running, health not 200; 2 bad root or bad argument; 3 not running |
| `stop.sh` | 0 stopped or not running; 1 still running after KILL (the pidfile stays); 2 the pidfile's pid is another program now (nothing sent), bad root, bad argument or bad `GC_STOP_TIMEOUT`; 3 managed by systemd (nothing sent) |
| `scripts/health` | 0 every expected namespace is mounted (and the commit matches); 1 missing, too few tools, or wrong commit; 2 unreachable, bad response, bad `--url`, or nothing to check (bad expect item, empty list, missing sub-server folder) |

## Host prerequisites

These are system packages; the scripts never install them (no `sudo`, no `apt`). On a new host,
ask the owner to install what is missing.

| Package | Why | Pi 5 |
|---|---|---|
| `python3.13`, `python3-venv` | `install.sh` builds the venvs with it | installed |
| `libegl1`, `libgles2` | the MediaPipe pose backend (ROY-670) loads `libEGL.so.1` and `libGLESv2.so.2` | installed, 1.7.0-1+b2 (checked 2026-12-11 with `dpkg -s`) |
| `curl` (optional) | `status.sh` and `start.sh` probe `/api/health`; without it they fall back to `python3` | installed |

## What start.sh sets up

- Runs `<root>/.venv/bin/python -m groundedcoach.api` from `<root>/app` with `nohup` in its own
  session (`setsid`), so it keeps running after the SSH session ends.
- Writes `<root>/run/gc-backend.pid` (pid), `gc-backend.state` (port, start identity, start time,
  commit) and appends output to `gc-backend.log`. Only one `start.sh` runs at a time per root
  (`run/start.lock`; a lock left by a `start.sh` that died is taken over).
- Waits until `GET /api/health` answers 200 (`GC_START_TIMEOUT`, default 60 s).
- Exports, unless already set: `GC_API_PORT=8080`, `GC_ENV_FILE=<root>/env/gc.env`,
  `GC_RUNS_DIR=<root>/runs`, `GC_DATA_DIR=<root>/data`, `GC_MODEL_DIR=<root>/models`,
  `GC_COMMIT=<app/.gc_commit>` (what `/api/health` reports), and points `XDG_CACHE_HOME` and
  friends into the root. The process environment wins over the env file, so change these by
  exporting them before `start.sh`, not in `gc.env`.
- Guard switch: while `<root>/env/gc.env` does not exist and `GC_API_KEYS` is not given, it exports
  `GC_API_OPEN=1` and prints `api open: no env file`. Once the owner puts the env file in place
  the guard module (D7a1) takes over; with `GC_API_KEYS` on the command line (D7a4's 401 test) it
  is not exported either.
- Refuses when `127.0.0.1:<port>` is already taken, or when the systemd unit is active.
- Pose model check: builds the configured pose backend once (default MediaPipe full, model file
  `<GC_MODEL_DIR>/mediapipe/pose_landmarker_full.task`). With `GC_API_RUNNER=orchestrator` (real
  analysis) a missing model stops the start (exit 1); with the default fixture runner it only warns.
  Either way it prints the command that fetches the model on this host. It never falls back to
  another backend.

## Pose model (once per host)

The model files are not in the repo and `push.sh` does not fetch them. On a new host, or when
`start.sh` prints `pose: mediapipe model not found`, run the command it prints, e.g.:

```bash
cd ~/fitness_coach/gc-final/app && PATH=~/fitness_coach/gc-final/.venv/bin:$PATH \
  UV_PROJECT_ENVIRONMENT=~/fitness_coach/gc-final/.venv \
  GC_MODEL_DIR=~/fitness_coach/gc-final/models scripts/fetch_pose_models.sh full
```

It downloads into `models/mediapipe/` (pinned commit, sha256 checked, 9 MB for full) and skips a
file that is already there. Model files elsewhere under `models/` (e.g. ones copied by hand to
`models/` itself) are not used.

`stop.sh` signals only the pid in the pidfile, and only after checking that it still is this
backend: the command line has `-m groundedcoach.api` and the start identity is the recorded one (a
reused pid has a different one). On Linux that identity is the boot id plus the start tick from
`/proc/<pid>/stat`, not the wall-clock start time: the Pi 5 has no RTC battery, so its clock jumps
when NTP syncs after boot, and `ps` would then show another start time. It never stops anything by
name, and it does nothing while the systemd unit is active (exit 3).

## Health: why a list of names

A 200 from `/api/health` proves little, so `scripts/health` compares the answer's namespaces
(and their tool counts) with an expected list: `--expect a,b,c`, else `GC_HEALTH_EXPECT`, else
every `NAMESPACE` declared in `src/groundedcoach/mcp/servers/*.py`. Each item is one of:

- `name`: mounted, i.e. `/api/health` lists it. 0 tools is fine: `coach` has only prompts and
  `standards` only resource templates.
- `name:N`: mounted with at least N tools. Use this for a sub-server mounted through a proxy
  (another host): when it goes away, FastMCP 4.0.3 keeps the name and silently drops its tools,
  without an error. Example: `GC_HEALTH_EXPECT=judge,standards,vision:2`.

```
$ GC_HEALTH_EXPECT=judge,standards,no_such_server scripts/health --url http://127.0.0.1:8080
...
missing: no_such_server (not mounted)
health: FAIL (1 problem(s))                       (exit 1)
```

Add `--commit "$(cat ~/fitness_coach/gc-final/app/.gc_commit)"` to also check that the running
process is the code that was pushed last (a push does not restart the backend).

## After a push

A push replaces `app/` but not the running process. Restart it:

```bash
ssh "$GC_PI_SSH" 'bash ~/fitness_coach/gc-final/app/deploy/pi/stop.sh; bash ~/fitness_coach/gc-final/app/deploy/pi/start.sh'
```

## After a reboot

Nothing starts the backend by itself until the owner enables the systemd unit. Start it by hand
with `start.sh` (the pidfile from before the reboot is recognised as stale).

## If the process dies when the SSH session ends

`start.sh` detaches with `nohup` and `setsid`; on Debian that should be enough. To check: log
out, log in, `status.sh` still shows the same pid. If it does not, start it in the foreground inside tmux
and leave the tmux session running. `--foreground` writes the same pidfile, so `status.sh` and
`stop.sh` work as usual:

```bash
ssh -t "$GC_PI_SSH" tmux new -s gc
bash ~/fitness_coach/gc-final/app/deploy/pi/start.sh --foreground   # Ctrl-b d to detach
```

If the host kills every user process at logout (systemd-logind `KillUserProcesses=yes`), tmux dies
too. Then only the owner can fix it: enable the systemd unit (next section).

## Enable start on boot (owner only)

Agents do not do this. It needs `sudo` and changes how the machine boots.

1. Put the env file in place: `~/fitness_coach/gc-final/env/gc.env` (keys; nobody prints it).
2. Copy `deploy/pi/systemd/gc-backend.service.example` to `/etc/systemd/system/gc-backend.service`
   and replace `<user>`.
3. Stop a manually started backend: `bash ~/fitness_coach/gc-final/app/deploy/pi/stop.sh`.
4. `sudo systemctl daemon-reload && sudo systemctl enable --now gc-backend`.
5. Check: `systemctl status gc-backend`, `bash .../status.sh` (prints "managed by systemd"),
   `scripts/health --url http://127.0.0.1:8080`.

From then on `start.sh` and `stop.sh` refuse (exit 3, `managed by systemd`) so two backends never
fight over the port and systemd stays in charge; a new version needs
`sudo systemctl restart gc-backend` after the push.

## Before a demo (rehearsal checklist)

- [ ] `status.sh` says running, `health=200`.
- [ ] `scripts/health --url http://127.0.0.1:8080 --commit "$(cat ~/fitness_coach/gc-final/app/.gc_commit)"` exits 0.
- [ ] Clear old uploads once before leaving (D7a3): first look at the list, then delete:
      ```bash
      cd ~/fitness_coach/gc-final
      GC_RUNS_DIR="$PWD/runs" .venv/bin/python -m groundedcoach.ingest.retention --older-than 24h --dry-run
      GC_RUNS_DIR="$PWD/runs" .venv/bin/python -m groundedcoach.ingest.retention --older-than 24h
      ```
- [ ] `ss -ltnp | grep python` shows only `127.0.0.1` ports.

## Mac mini fallback

Same scripts, run on the Mac mini (`GC_PI_SSH=local bash deploy/pi/push.sh`, then
`bash ~/fitness_coach/gc-final/app/deploy/pi/start.sh`). `/api/health` then reports the Mac mini's
host name. macOS has no systemd, so the systemd check is skipped.
