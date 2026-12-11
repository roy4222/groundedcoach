# Tailnet-only HTTPS entry: tailscale serve (D7a4 step 2)

A phone browser opens the camera only on HTTPS, and an HTTPS page cannot call an `http://` API.
Until the Cloudflare Tunnel exists (D7a5), development machines and team phones that are in the
tailnet reach the backend over HTTPS with `tailscale serve`. Only devices in the tailnet can see
it. Funnel (public internet) is never used.

```bash
bash deploy/tailscale/serve.sh on       # https://<machine>.<tailnet>.ts.net/api/... -> http://127.0.0.1:8080/api/...
bash deploy/tailscale/serve.sh status   # tailscale's own status, then: ours on/off, other paths, funnel off
bash deploy/tailscale/serve.sh off      # removes only our entry
```

What it runs:

```bash
tailscale serve --bg --https=443 --set-path=/api http://127.0.0.1:8080/api   # on
tailscale serve --https=443 --set-path=/api off                              # off
```

- `off` always names the path. `tailscale serve --https=443 off` without `--set-path` would
  remove every entry on that port, and `tailscale serve reset` wipes the whole machine's config;
  other services on the Pi may use serve, so the script never does either.
- Before `on` and `off` it reads `tailscale serve status --json`. It refuses (exit 3) and changes
  nothing if our path on that port already points somewhere else, if another entry holds a parent
  path such as `/` on that port (ours would take its `/api/...` requests), if the port does raw TCP
  forwarding, or if Funnel is on for that port. Entries on other paths or ports are left as they are.
- tailscale's own output is shown as it runs; with `timeout` installed (Linux) a call that waits
  longer than 60 s (for example for HTTPS to be enabled) is stopped.
- Running `on` twice is a no-op; `off` when nothing is on is a no-op.

## The path prefix

Tailscale strips the mount path before proxying and then joins the request path onto the target's
path (tailscale v1.104.2 source, `ipn/ipnlocal/serve.go`: `http.StripPrefix(mountPoint)` then
`ProxyRequest.SetURL(target)`). So the target repeats `/api`:
`/api/health` → strip `/api` → `/health` → target `.../api` → `/api/health`.
That is read from the source, not yet run on the Pi: acceptance step 6 (`/api/health` answers 200
through the ts.net URL) is the proof. If the Pi's version behaves differently, use
`GC_TS_SERVE_PATH=/` (the whole backend, still tailnet only and still behind the D7a1 guard).

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `GC_PORT` / `GC_API_PORT` | 8080 | Backend port on 127.0.0.1. If both are set they must be equal |
| `GC_TS_HTTPS_PORT` | 443 | HTTPS port on the tailnet name. Use 8443 when 443 is taken; the URL becomes `https://<name>:8443/api/...` |
| `GC_TS_SERVE_PATH` | `/api` | Path to expose; `/` exposes the whole backend |

Exit codes: 0 ok; 1 tailscale failed; 2 usage or settings error; 3 refused (another entry holds
the path or port, or Funnel is on there); 4 tailscale denied this user.

## Needs Boss once

- Tailscale admin console: MagicDNS and HTTPS certificates turned on. Team phones joined to the
  tailnet.
- If `serve.sh on` exits 4 (access denied), run once on the Pi:
  `sudo tailscale set --operator=$USER`. The script never uses sudo.

## Notes

- Using HTTPS puts the machine's ts.net name into public Certificate Transparency logs. Never write
  that name into the repo (`scripts/scan_public.sh` flags `*.ts.net`).
- Requests arrive at the backend from 127.0.0.1 with `X-Forwarded-For` set to the tailnet address
  and no `Cf-Connecting-Ip`, so the D7a1 rate limit counts all tailnet clients as one source.
  Fine for development; the public entry is the tunnel.
- Over Tailscale, send live frames over WebSocket, not WebRTC (there are community reports of
  WebRTC failing to connect over tailnets).

## Acceptance on the Pi (after X4a step 2 and D7a1 are merged)

From the Mac mini, with the Pi's SSH target in `GC_PI_SSH` (never in the repo):

```bash
ssh "$GC_PI_SSH" 'bash ~/fitness_coach/gc-final/app/deploy/tailscale/serve.sh on'
ssh "$GC_PI_SSH" 'tailscale serve status'            # our /api entry; no "Funnel" anywhere
curl -s "https://<pi ts.net name>/api/health"         # 200; commit equals the Pi's
ssh "$GC_PI_SSH" 'bash ~/fitness_coach/gc-final/app/deploy/tailscale/serve.sh off'
ssh "$GC_PI_SSH" 'tailscale serve status'            # our entry gone, others (if any) still there
```

`tests/deploy/test_tailscale_serve.py` covers the same logic against a fake `tailscale`.
