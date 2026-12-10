"""官方 mcp SDK client 經 stdio 連 GroundedCoach server（D9）。每步印一行 JSON。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def emit(label: str, obj) -> None:
    print(json.dumps({label: obj}, ensure_ascii=False))


def _dump(result) -> object:
    return {
        "isError": result.is_error,
        "content": [getattr(c, "text", None) for c in result.content],
    }


async def main(session_id: str) -> int:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "groundedcoach.mcp_server"],
        env=os.environ.copy(),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            emit("tools", sorted(t.name for t in tools.tools))
            emit(
                "get_session",
                _dump(await session.call_tool("get_session", {"session_id": session_id})),
            )
            emit(
                "get_rep_table",
                _dump(await session.call_tool("get_rep_table", {"session_id": session_id})),
            )
            emit(
                "check_claim",
                _dump(
                    await session.call_tool(
                        "check_claim",
                        {
                            "session_id": session_id,
                            "claim_text": "You did 5 reps",
                            "claim_type": "count",
                        },
                    )
                ),
            )
            templates = await session.list_resource_templates()
            emit("resource_templates", sorted(t.uri_template for t in templates.resource_templates))
            res = await session.read_resource("rules://bicep_curl")
            emit("rules://bicep_curl", [getattr(c, "text", None) for c in res.contents])
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", default="sample-bicep-0001")
    sys.exit(asyncio.run(main(ap.parse_args().session)))
