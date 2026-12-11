# Connecting MCP Inspector to the main MCP server (ROY-642, D1g)

Goal: show that the same MCP server can be called by an independent client, the official
[MCP Inspector](https://github.com/modelcontextprotocol/inspector). Acceptance needs **3 screenshots** (tools,
resources, prompts), each showing the **clock** and the **mounted names** (`<namespace>_<name>`,
`gc://<namespace>/...`).

Run the server and the Inspector **on the same machine** (the one with a browser). Tested with
Inspector 2.18.0 (npm package `@modelcontextprotocol/inspector`), fastmcp 4.0.3, mcp 2.2.0;
Inspector 2.18.0 wants Node `^22.23.4` or newer. The commands below pin that version:

```bash
export INSPECTOR_VERSION=2.18.0
```

## 1. Start the server with a fresh token

```bash
# A throwaway token for this session only. Do not paste it anywhere else.
export GC_MCP_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
uv run python -m groundedcoach.mcp --transport http          # http://127.0.0.1:8765/mcp
```

Without `GC_MCP_TOKEN` the server refuses to start; that is expected (see `docs/mcp/security.md`).
By default every name in the naming table is served (real servers first, D1c stubs fill the rest), so all three
lists have entries.

## 2. Web UI (screenshots)

In a second terminal **in which `GC_MCP_TOKEN` is set**:

```bash
npx "@modelcontextprotocol/inspector@$INSPECTOR_VERSION"
```

It prints a local URL (default port 6274) with its own launch token; open it.

1. Add a server: transport **Streamable HTTP** (`http`), URL `http://127.0.0.1:8765/mcp`.
2. Add a custom request header `Authorization` with value `Bearer <token>` (print the token with
   `echo "$GC_MCP_TOKEN"` in that terminal; keep it out of the screenshots).
3. Connect. Without the header the server answers 401 and the Inspector starts an OAuth flow instead; that is the
   expected failure.
4. **Screenshot 1, Tools:** list tools, call one read-only tool, e.g. `session_get_report` with
   `session_id = s1`. The list must show prefixed names such as `vision_analyze_set`.
5. **Screenshot 2, Resources:** list resource templates and read one, e.g. `gc://standards/rules/bicep_curl`.
6. **Screenshot 3, Prompts:** list prompts and get one, e.g. `coach_report` with `session_id = s1`,
   `user_id = demo`, `lang = en`.

Each screenshot must show the system clock and the mounted names. Attach them to the ticket, not to the repo.

## 3. CLI (no browser, same checks)

The same calls through the Inspector's CLI mode. These were run on the ticket's machine; output is in the PR.

```bash
I="npx @modelcontextprotocol/inspector@$INSPECTOR_VERSION --cli http://127.0.0.1:8765/mcp --transport http"
H="Authorization: Bearer $GC_MCP_TOKEN"

$I --method tools/list                      # no header: fails (exit 3, auth_required)
$I --header "$H" --method tools/list
$I --header "$H" --method tools/call --tool-name session_get_report --tool-arg session_id=s1
$I --header "$H" --method resources/templates/list
$I --header "$H" --method resources/read --uri gc://standards/rules/bicep_curl
$I --header "$H" --method prompts/list
$I --header "$H" --method prompts/get --prompt-name coach_report --prompt-args session_id=s1 user_id=demo lang=en
```

The token appears in the process list while these run; use a throwaway token as above.

## 4. Check which namespaces are real

```bash
uv run python scripts/mcp_health.py                  # real / remote / stub / missing / down per namespace
uv run python scripts/mcp_health.py --require-real   # non-zero while any stub is left
```
