# Public entry: Cloudflare Tunnel (D7a4)

Phones on mobile data reach the backend on the Pi at home through a **named** Cloudflare Tunnel.
The Pi only connects outwards; no router port is opened. Only `https://<public host>/api/...`
reaches the backend. Every other path (`/mcp`, `/`, `/apix`) and every other hostname gets a 404
from cloudflared and never touches the backend. The website is hosted by Cloudflare separately and
is not on the data path: uploads and live connections go straight to this entry.

```
phone --HTTPS--> Cloudflare edge --named tunnel--> cloudflared on the Pi --^/api/ only--> 127.0.0.1:8080
                                                                        \--anything else--> 404
```

Setting up the real tunnel, DNS and boot start is Boss's job (D7a5). Agents only prepare and test
these files; they never install cloudflared, create tunnels or DNS records, or start the tunnel.

| File | What it is |
|---|---|
| `config.example.yml` | The ingress rules with placeholders only: rule #0 hostname + `^/api/` → backend, rule #1 catch-all → 404 |
| `render.sh` | Prints the real config for this host from the template and `GC_*` values (see below) |
| `wizard.sh` | Step-by-step setup for Boss: each step shows the command, how to confirm it, where to look on failure. `--dry-run` executes nothing |
| `probe_limits.sh` | Uploads 120 MB through the entry and reports whether Cloudflare or the backend refused it |
| `cloudflared-gc.service.example` | systemd unit template to start the tunnel at boot (Boss installs it; wizard step 12) |

## Check the rules without a tunnel

Works on any machine with cloudflared; no Cloudflare account, credentials file or network needed.

```bash
( # subshell: the placeholders must not stay in your shell (the wizard refuses them anyway)
T=$(mktemp -d)
export GC_PUBLIC_HOST=gc.example.com GC_TUNNEL_ID=00000000-0000-0000-0000-000000000000
bash deploy/tunnel/render.sh > "$T/config.yml"
cloudflared tunnel --config "$T/config.yml" ingress validate                                  # OK, exit 0
cloudflared tunnel --config "$T/config.yml" ingress rule "https://$GC_PUBLIC_HOST/api/health"  # Matched rule #0
cloudflared tunnel --config "$T/config.yml" ingress rule "https://$GC_PUBLIC_HOST/mcp"         # Matched rule #1 (404)
# red: without the path rule, /mcp would reach the backend
sed '/path:/d' "$T/config.yml" > "$T/nopath.yml"
cloudflared tunnel --config "$T/nopath.yml" ingress rule "https://$GC_PUBLIC_HOST/mcp"         # Matched rule #0
)
```

`ingress rule` exits 0 whichever rule it matches: read its text, not its exit code.
`uv run pytest tests/deploy -q` runs the same checks when cloudflared is on `PATH` (or
`GC_TEST_CLOUDFLARED` points to it) and skips them otherwise.

## render.sh inputs

| Variable | Meaning |
|---|---|
| `GC_PUBLIC_HOST` | Public hostname, e.g. `gc.example.com` (required; no scheme, port, path or wildcard) |
| `GC_TUNNEL_ID` | Tunnel UUID printed by `cloudflared tunnel create` (required) |
| `GC_PORT` / `GC_API_PORT` | Backend port on 127.0.0.1 (default 8080). If both are set they must be equal |
| `GC_TUNNEL_CREDENTIALS` | Credentials JSON (default `~/.cloudflared/<GC_TUNNEL_ID>.json`) |
| `GC_TUNNEL_PROTOCOL` | `auto`, `http2` or `quic`; adds `protocol:` to the config. Use `http2` when outbound UDP 7844 is blocked |

`render.sh --env-file <file>` fills unset variables from `KEY=VALUE` lines of that file. It reads
only the names above and never sources the file, so pointing it at a shared env file does not run
or print anything else in it. Bad or missing input exits 2 with an empty stdout, so
`render.sh > config.yml.new && mv config.yml.new config.yml` never leaves a broken config behind.

The wizard is stricter: it refuses placeholder hostnames (`example.com`/`.net`/`.org`, `.example`,
`.invalid`, `.test`, `.localhost`) unless `--dry-run`, and its step 7 ignores `GC_TUNNEL_ID`,
`GC_TUNNEL_CREDENTIALS` and `GC_TUNNEL_PROTOCOL` from the environment: the ID and protocol come
from the `tunnel.env` that step 6 wrote, the credentials from the default path.

## Set up the real tunnel (Boss, on the Pi)

```bash
bash deploy/tunnel/wizard.sh --dry-run   # read every step first; runs nothing
bash deploy/tunnel/wizard.sh             # do it; asks before each step, re-run to continue
```

The steps: backend answers on 127.0.0.1 → install cloudflared → outbound port 7844 → `cloudflared
tunnel login` → `tunnel create` → save hostname, tunnel ID and protocol → render and check the
rules → DNS (`tunnel route dns`) → run in the foreground with a pidfile and check `/api/health` 200
and `/mcp` 404 through the public name → probe the upload limit → stop the foreground run → install
the boot unit. Reboot and the phone test on mobile data are D7a5.

What ends up on the host, all outside the repo:

| Path | What | Secret |
|---|---|---|
| `~/.cloudflared/cert.pem` | Account login certificate from `tunnel login` | yes |
| `~/.cloudflared/<tunnel id>.json` | Tunnel credentials | yes |
| `$GC_DEPLOY_ROOT/tunnel/tunnel.env` | `GC_PUBLIC_HOST`, `GC_TUNNEL_ID`, `GC_TUNNEL_PROTOCOL` | no, but not for the repo |
| `$GC_DEPLOY_ROOT/tunnel/config.yml` | Rendered config | no, but not for the repo |
| `$GC_DEPLOY_ROOT/run/cloudflared.pid` | PID of the foreground run | no |

Never paste the two secret files, or a tunnel token, into the repo, a PR or a ticket.

## Upload size probe

```bash
bash deploy/tunnel/probe_limits.sh                        # 120 MB to https://$GC_PUBLIC_HOST/api/jobs
bash deploy/tunnel/probe_limits.sh --size-mb 90           # below the edge limit: should reach the backend
bash deploy/tunnel/probe_limits.sh --url http://127.0.0.1:8080/api/jobs   # backend only, no edge
```

It posts a multipart form (field `video`, zeros) **without** the demo code, and no demo code ever
goes through this script. Once D7a1 is merged the backend checks the size before the code, so a
too-large upload still gets a size answer. The script keeps nothing itself, but a size the backend
accepts can become a real job: while the backend still runs open (D7a1's `GC_API_OPEN=1`, no demo
code needed), `--size-mb 90` may be stored and analyzed like any upload. The last line is
`blocked_by=cloudflare|backend|none|unknown`. Headers cannot tell who answered (Cloudflare marks
every proxied answer with `server: cloudflare` and `cf-ray`), so the body decides: the backend
answers errors as JSON `{"error": {...}}`, the edge answers with its own HTML page.

## Prerequisites and what to do when they fail

1. **No cloudflared on the Pi.** Wizard step 2 takes the latest release from Cloudflare's GitHub,
   downloads that release's `.deb` into a private temp directory, checks it against the SHA-256 in
   the same release's notes (`sha256sum -c`) and installs it only when it matches (Boss; it changes
   the machine). The temp directory is removed either way.
2. **Outbound port 7844.** The tunnel needs TCP or UDP 7844 outbound (wizard step 3 checks TCP).
   If only UDP is blocked the foreground run logs QUIC errors: stop it, `export
   GC_TUNNEL_PROTOCOL=http2`, run the wizard again (step 6 saves it in `tunnel.env`, so later runs
   and the boot unit keep it; step 7 re-renders the config) and start it again. To go back to the
   default later, do the same with `GC_TUNNEL_PROTOCOL=auto`. If TCP is blocked too, this network
   cannot run a tunnel; use another uplink.
3. **Tailscale `--set-path`** strips the path prefix: see `deploy/tailscale/README.md` (added with
   the Tailscale step of D7a4).
4. **The 100 MB request limit is inferred from Cloudflare's docs** (it depends on the zone's plan).
   D7a5 measures it with `probe_limits.sh` (120 MB). The backend's own cap will be 95 MB once
   D7a1 is merged.

## Design notes

- Named tunnel, never a Quick Tunnel (`trycloudflare.com`): its URL changes on every start and it
  does not support Server-Sent Events.
- The repo holds placeholders only. The real hostname and tunnel ID live in `tunnel.env` on the
  host; `scripts/scan_public.sh --path deploy` must report 0 hits.
- Development runs cloudflared in the foreground with `--pidfile`; boot start is the systemd unit
  from the template, installed by Boss. Stop the foreground run before enabling the unit.
- Backup host (Mac mini): its own hostname and its own tunnel. Never run connectors from two
  machines on one tunnel: Cloudflare spreads requests across both, which is not failover.
- Cloudflare drops a request that gets no response for about 100–125 s, and closes idle
  WebSockets. So analysis is always asynchronous (upload answers 202, then poll), and live
  WebSockets send heartbeats (D7b3). WebRTC media does not go through the tunnel (no UDP; D7b2).
- The path rule is the first gate. The second is the backend guard (D7a1, once merged), which
  will also answer 404 for `/mcp` when a request carries Cloudflare's `Cf-Connecting-Ip` header.

## Known limits

- cloudflared matches `^/api/` against the decoded path without resolving dot segments, so
  `/api/../mcp` and `/api/%2e%2e/mcp` match rule #0 (checked with cloudflared 2026.12.0
  `ingress rule`). They reach the backend as `/api/..` paths, and the backend does not resolve dot
  segments either (checked with uvicorn 0.54 + Starlette 1.10: such paths answer 404, never the
  `/mcp` mount). Keep it that way: do not add path normalization in front of the backend.

## Pre-departure checklist

Run on the morning of the demo, from a phone on mobile data where it says so.

- [ ] `https://$GC_PUBLIC_HOST/api/health` from a phone on mobile data: 200, and `commit` is the
      deployed commit.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' https://$GC_PUBLIC_HOST/mcp` prints `404`.
- [ ] `systemctl is-active cloudflared-gc.service` prints `active`, and it came back after a reboot.
- [ ] The 10-minute continuous run from X4c is within budget (paste the number into D7a5).
- [ ] The backup URL (Mac mini, its own hostname and tunnel) answers `/api/health` with 200, and
      the frontend can switch to it (D8b1).
