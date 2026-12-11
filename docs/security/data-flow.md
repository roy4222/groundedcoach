# Where video and keyframes go, and how long they stay

Retention rules decided by the project owner on 2026-12-10. The **Enforced by** column
names the work item that implements each rule. Items marked *planned* are not in the
code yet; check the linked item before you describe them as enforced.

## Path of an uploaded video

```
phone browser ──HTTPS──▶ Pi ingress (Cloudflare Tunnel, /api/ only)
                          └─▶ API on 127.0.0.1 (D1e; guard D7a1)
                                ├─ original upload   runs/uploads/<job_id>/source<ext>
                                ├─ normalised video  (D7a2)
                                ├─ keyframes ──HTTPS──▶ cloud decision model (OpenRouter)
                                └─ report + session JSON   $GC_DATA_DIR/users/<user_id>/reports/ (D5a store), runs/sessions/
```

- Cloudflare hosts only the website. Uploads go straight to the Pi's ingress, so the
  website host is not on the data path. The tunnel carries the request but stores nothing.
- Keyframes (still images picked from the video) are the only media sent off the Pi.
  They go to the cloud decision model through OpenRouter. The full video is never sent.
- Live mode frames are kept in memory only and never written to disk.

## Retention

| Data | Kept | Enforced by |
|---|---|---|
| Original upload | deleted as soon as normalisation succeeds | D7a2 (*planned*) |
| Normalised video | 24 hours | D7a3 cleanup (*planned*) |
| Keyframes on the Pi | 24 hours | D7a3 cleanup (*planned*) |
| Keyframes sent to the decision model | per the model provider's policy (not under our control) | n/a |
| Report and session JSON | kept, not deleted | D5a store (reports), D1e (sessions); no cleanup by design |
| Job progress events (`runs/jobs/<job_id>.events.jsonl`) | kept; never contain images (D1e rejects `data:image/` in events) | D1e |
| API access log (`runs/api_access.jsonl`) | kept; method, path, status, time, `key_id` only, no IP addresses or codes | D7a1 |
| Live mode frames | memory only | D7b1+ (*planned*) |

## What protects the data in transit and at the door

- HTTPS between the phone and the ingress, and between the Pi and the decision model.
- The API needs the demo code, limits upload size and rate, and refuses forwarded
  requests outside `/api/` (see [api.md](api.md)).
- The demo code and model API key stay in the Pi's environment file. They are never
  in the repo or the browser bundle.
