# API security (D7a1)

Who can call the GroundedCoach HTTP API, where the secrets live, what the limits are,
and why MCP is not reachable from the internet. Code: `src/groundedcoach/api/security.py`
(entry point), `guard.py`, `upload_guard.py`, `guard_settings.py`. Variables: `env.d/D7a1.env`.

## Who can call it

- The backend runs on a Raspberry Pi at home and binds to `127.0.0.1` only (D1e).
  The internet reaches it only through the ingress (Cloudflare Tunnel, D7a4/D7a5),
  which forwards `/api/` only.
- Every `/api/` endpoint needs the **demo code**, one shared passcode that is typed
  in at the demo. The browser sends it as `Authorization: Bearer <code>`.
  There are no user accounts and no login (out of scope).
- Exceptions, declared on the endpoint itself with the `gc_auth` attribute:
  - `none`: public. Only `GET /api/health`.
  - `live_id`: the endpoint checks a live-session id itself, for WebSocket and
    live signalling, where browsers cannot set headers (D7b1+).
  - `signed`: the demo code **or** a short-lived signed URL. Only
    `GET /api/sessions/{id}/video`, because a `<video>` tag cannot send the code
    (D8b1, see "Signed video URLs" below).
  - `code` (default): needs the demo code. Unknown `/api/` paths also need it, so
    callers without the code cannot probe which endpoints exist (they get 401, not 404).
- Codes are compared in constant time (`hmac.compare_digest`) against every configured
  code.
- Fail closed: if `GC_API_KEYS` is empty and `GC_API_OPEN=1` is not set, the server
  refuses to start (exit code 1, one-line reason). A typo in a `gc_auth` value also
  stops startup, and so does a code that is not printable ASCII without spaces
  (browsers can only send latin-1 headers, so such a code could never match).

## Where the secrets live

| Secret | Where | Never in |
|---|---|---|
| Demo code (`GC_API_KEYS`) | the Pi's environment file, put there by the project owner (D7a5) | the repo, logs, error messages, `repr()` |
| Model API key (`OPENROUTER_API_KEY`) | the Pi's environment file; read only in `config.Settings.api_key` | the repo, logs, session JSON, the browser |
| MCP token (planned, D1b/D1g) | defined by D1g, not by this API | the browser (MCP is local only) |

The access log identifies which code was used by `key_id`, the first 8 hex digits of
the code's SHA-256, never the code itself.

## Limits

| Check | Default | Over the limit | Variable |
|---|---|---|---|
| Request body size | 95 MB (95,000,000 bytes; at most 99,000,000), under Cloudflare's 100 MB per request | `413 too_large`, message states the limit | `GC_UPLOAD_MAX_BYTES` |
| Uploads (`POST /api/jobs`) per source | 5 per minute | `429 rate_limited` + `Retry-After` | `GC_RATE_UPLOADS_PER_MIN` |
| Other `/api/` calls per source | 600 per minute | `429 rate_limited` + `Retry-After` | `GC_RATE_CALLS_PER_MIN` |
| Wrong demo codes per source | 10 per minute | `429` for every code-protected call, including a correct code, until the window passes | fixed (`guard.WRONG_CODES_PER_MIN`) |

- The size check reads `Content-Length` and also counts the bytes actually received,
  because chunked uploads have no `Content-Length`.
- The size limit has one source, `groundedcoach.api.limits` (the same number
  `GET /api/limits` tells the frontend). If `GC_UPLOAD_MAX_BYTES` is out of range the
  server still starts, but `GET /api/limits` and every request through the guard
  answer `500 internal`, so nothing gets in with a broken limit.
- "Source" is the visitor address Cloudflare sends in `Cf-Connecting-Ip`. Through the
  tunnel every connection comes from localhost, so the socket address is used only
  when the header is missing.
- Limits are kept in memory and reset on restart. There is only one host, so this is enough.
- Errors use the contract format `{"error": {"code", "message"}}`.

## Order of checks

```
access log → forwarded request outside /api/ → 404 → CORS (preflight answered here)
  → body size → demo code → rate limit → endpoint
```

- The browser's CORS preflight (`OPTIONS`, no demo code) is answered before the
  demo-code check; otherwise every request from the phone would fail. Allowed origins
  come from `GC_CORS_ORIGINS` (exact origins, no `*`). Allowed methods are `GET`, `POST`,
  `PUT`, `DELETE` (ending a live session) and `OPTIONS`; allowed request headers are
  `Authorization` and `Content-Type`. A preflight from any other origin gets no
  `Access-Control-Allow-*` headers.
- 401, 413 and 429 responses carry CORS headers, and `Retry-After` is exposed, so the
  web app can show the reason.

## MCP is not exposed

- First layer: the ingress forwards only `/api/` (D7a4).
- Second layer (here): any request that carries a forwarding header (`Cf-Connecting-Ip`,
  `X-Forwarded-For`, `Forwarded`, `X-Real-IP`, `True-Client-IP`) and is outside `/api/`
  gets `404`. This covers `/mcp` and anything mounted later. Local MCP clients on the
  Pi do not send these headers and keep working. MCP's own token and audit log are
  separate (D1b/D1g).

## Signed video URLs (D8b1)

`GET /api/sessions/{id}` (needs the code) fills `media.video_url` with
`/api/sessions/{id}/video?exp=<unix seconds>&sig=<hex>` and `media.expires_at` with the
same time, when the session has an uploaded video; otherwise both stay `null`.
`exp` is the earlier of "signature lifetime from now" and "when the D7a3 cleanup deletes
the file", so `expires_at` is when that URL stops working.
Code: `src/groundedcoach/api/media_urls.py`, `routes/video.py`.

- `sig` is HMAC-SHA256 over the path and `exp`. A URL opens only that one video
  until `exp`; changing the path or `exp` breaks it. Bad or expired signatures get
  401 and do not count toward the wrong-code limit (they cannot be guessed).
- The signing key is 32 random bytes made at startup and kept in memory only (not on
  disk, not in logs). Restarting the backend invalidates old URLs; reloading the
  session gives new ones. It is not derived from the demo code, so a leaked URL cannot
  be used to guess the code offline.
- Lifetime: `GC_MEDIA_URL_TTL_SEC` (default 3600, max 86400; `env.d/D8b1.env`). The
  file itself is deleted on the D7a3 schedule (`GC_RETENTION_HOURS`); after that the
  endpoint returns 410 `media_expired` (404 `not_found` when the session never had an
  uploaded video). A page left open past `expires_at` has to reload the session to get
  a new URL.
- The video endpoint serves `uploads/<job_id>/normalized.mp4` (D7a2) when present,
  else the original upload, supports `Range` (206, needed by iPhone Safari) and sends
  `Cache-Control: no-store`.
- Keyframe images are not signed: `GET /api/sessions/{id}/keyframes/{keyframe_id}`
  still needs the code (PM 12/11: no new contract field), so the web app has to fetch
  them with the `Authorization` header.

## Access log

`$GC_RUNS_DIR/api_access.jsonl`, one JSON line per call (rejected calls included),
appended with `lockedfile.append_locked`:

```json
{"ts": "2026-12-11T02:00:00.123Z", "method": "POST", "path": "/api/jobs", "status": 202, "ms": 41, "key_id": "1a2b3c4d"}
```

It stores no query strings (so no URL signatures), no headers, no IP addresses and no
demo code.

This file is the only access log: `python -m groundedcoach.api` turns uvicorn's own
console access log off, because it prints whole URLs, signatures included.
Do not set `GC_API_LOG_LEVEL=trace` with real users: at that level uvicorn prints every
raw request, query string included.

## Open mode (`GC_API_OPEN=1`)

For tests, local development, and the Pi before the owner puts the real code in its
environment file. The demo code and rate limits are **off**; a warning is printed
once at startup. The size limit, CORS, the `/mcp` block and the access log stay on.

## No-code mode (`GC_API_NO_CODE=1`)

For a demo that only the tailnet can reach (ROY-784). The demo code is **off**, signed
media links are not checked, and a warning is printed once at startup. The rate limits,
the size limit, CORS, the `/mcp` block and the access log stay on. Behind Tailscale
serve every request comes from 127.0.0.1, so all tailnet devices share one rate-limit
budget. If `GC_API_OPEN=1` is also set, open mode wins.

## Known limits

- One shared code: anyone who sees it at the demo can use the API until it is changed.
  Change it by editing the environment file and restarting. Use a random code of at
  least 8 characters; the wrong-code limit slows guessing but does not replace a
  strong code.
- Per-source limits assume Cloudflare sets `Cf-Connecting-Ip`. An ingress that does not
  overwrite this header would let a client pick its own source address.
- Phones on the same venue Wi-Fi usually share one public address, so they share
  the 5-uploads-per-minute budget.
