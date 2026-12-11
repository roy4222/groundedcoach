# MCP server security (ROY-642, D1g)

How the main MCP server is protected when it speaks HTTP, and what that protection does **not** cover.
Variable names live in `env.d/D1g.env`; the code is `src/groundedcoach/mcp/remote.py` (token and remote
mounts) and `src/groundedcoach/mcp/http.py` (`/mcp` inside the API app).

## Rules

| Situation | What happens |
| --- | --- |
| `python -m groundedcoach.mcp --transport http` without `GC_MCP_TOKEN` | Refuses to start, one-line `GCError`, exit 1. Nothing is bound. |
| `GC_MCP_TOKEN` shorter than 32 characters or containing whitespace (HTTP or unknown transport) | Refuses to start. The value is never echoed. |
| HTTP request to `/mcp` without the token, or with a wrong one | `401`. |
| `--transport stdio` | `GC_MCP_TOKEN` is ignored (no network port). |
| `build_main()` called with an unknown transport (`None`, e.g. the health check or the API's own health route) | With `GC_MCP_TOKEN`: that token is installed. Without it: a verifier that accepts **no** token is installed, so serving that server over HTTP answers `401` to everything. In-process `Client(main)` is unaffected. |
| D1e API app (`python -m groundedcoach.api`) with `GC_MCP_TOKEN` | `/mcp` is mounted on the API's port, behind the same token. |
| D1e API app without `GC_MCP_TOKEN` | `/mcp` is **not** mounted (404); the API itself still starts and prints one warning line. |
| `GC_MCP_REMOTE_<NS>` set without `GC_MCP_REMOTE_<NS>_TOKEN` | Refuses to start. |
| `GC_MCP_REMOTE_<NS>` with a namespace that a local server file already uses | Refuses to start (no silent shadowing). |
| `GC_MCP_REMOTE_<NS>` URL with `user:pass@`, `?…` or `#…` | Refuses to start: the URL is printed by `--list`, the health check and error messages, so it must not carry secrets. |
| An API route file that also defines `/mcp` | The API refuses to start instead of letting that route shadow the authenticated endpoint. |

The bind address defaults to `127.0.0.1` (`GC_MCP_HOST`, from D1a). Binding another address is allowed only because
the token is always required for HTTP.

## Token handling

- `StaticTokenVerifier` (fastmcp 4.0.3, `fastmcp/server/auth/providers/jwt.py`) is a **plain-text comparison**: the
  token sits in memory as a string and is looked up in a dict. The fastmcp source marks it
  "Never use this in production - tokens are stored in plain text!". We use it because the alternative (JWT/OAuth)
  is out of scope for this course project. Consequences:
  - The token must be **long and random**: `python -c 'import secrets; print(secrets.token_urlsafe(32))'`
    (43 characters). The server refuses tokens under 32 characters.
  - The token lives **only in environment variables** (the runner machine's env file, managed by a human).
    Never in the repo, never in a command line that is logged, never in a screenshot.
  - There is one token for everyone. Rotating it means changing the env var and restarting the server
    (and every client).
- We are **pinned to fastmcp 4.0.3** (`pyproject.toml`). Security fixes in later fastmcp releases do not reach us
  until the pin is raised on purpose.
- Error messages and `repr()` never contain token values (tested in `tests/mcp/test_http_auth.py` and
  `tests/mcp/test_remote.py`).

## Remote servers (proxy)

`GC_MCP_REMOTE_<NS>=<url>` mounts another machine's MCP server under namespace `<ns>` through fastmcp's proxy
(Streamable HTTP only; the URL is never used to guess a transport).

- **fastmcp 4.0.3's proxy forwards the incoming `Authorization` header to the backend by default**
  (`PROXY_TRANSPORT_OPTIONS.forward_incoming_headers=True` in `fastmcp/server/providers/proxy.py`; upstream
  changed this in 4.2.8). Without care, every remote machine would receive our main token.
  Therefore `GC_MCP_REMOTE_<NS>_TOKEN` is **mandatory**: the proxy's client sends that token, which replaces the
  forwarded header. `tests/mcp/test_remote.py` checks that the backend sees the SHA-256 of its own token, not ours.
- When a backend goes down (or rejects our token), fastmcp only logs a warning and its tools **silently disappear**
  from the list. `scripts/mcp_health.py` connects to each remote directly and reports it as `down`, with the
  reason (for example `HTTP 401 Unauthorized` or `All connection attempts failed`), and exits non-zero.
- Every tool on a remote server must declare `readOnlyHint` (`@server.tool(annotations={"readOnlyHint": True})`,
  or `False` for writes), like local ones. D1a's read-only guard checks the mounted list at startup, so a remote
  tool without it makes the main server refuse to start, naming the tool and the remote URL.
- Each proxied call opens a new connection to the backend. Latency is measured in X7a, not here.
- Connecting to a backend times out after 5 seconds, so a machine that is off does not stall every list call for
  30 seconds. Reads keep the MCP default (300 seconds) because a remote tool may legitimately run long (for example
  video analysis on the Pi); a backend that accepts the connection and then hangs still stalls list calls until then.
  The health check probes each remote first (10-second limit) and does not mount the ones that fail.
- Traffic between machines is plain HTTP unless the URL is `https://`. Use the tailnet (WireGuard-encrypted)
  between machines. `/mcp` is **not** exposed through Cloudflare Tunnel or Tailscale Funnel.

## What the token does not protect

- **`user_id` is not a login.** Anyone holding the token can pass any `user_id` and read or write that person's
  data (profiles, sessions). The token separates "us" from "everyone else"; it does not separate users.
- fastmcp's Host/Origin guard (`http_host_origin_protection`) is off by default in 4.0.3 and we do not turn it on;
  the token is the only gate.
- Rate limiting, upload limits and the public entry point are C-block work (D7a1, D7a4), not this ticket.
