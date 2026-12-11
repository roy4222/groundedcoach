"""10 讀標準（D1f）：standards 的兩個 resource → ctx.data["rules"]、ctx.data["questions"]。

URI 照命名表（contracts/mcp/standards.json）；事件與紀錄裡的名字是模板，不帶動作 id 的值。
"""

from __future__ import annotations

import re

from groundedcoach.agents.base import JobContext, Station, StationError
from groundedcoach.agents.runner import require_mcp, resource_data

RULES_URI = "gc://standards/rules/{exercise}"
QUESTIONS_URI = "gc://standards/questions/{exercise}"
EXERCISE_RE = re.compile(r"^[a-z0-9_]{1,64}$")  # 要放進 URI 路徑：只收小寫英數與底線


class StandardsStation(Station):
    name = "standards"
    display_name = "Read standards"
    required = True

    async def run(self, ctx: JobContext) -> None:
        mcp = require_mcp(ctx)
        if not EXERCISE_RE.match(ctx.exercise or ""):
            raise StationError("bad_exercise", "exercise id must match ^[a-z0-9_]{1,64}$")
        uri = {"exercise": ctx.exercise}
        ctx.data["rules"] = resource_data(await mcp.read_resource(RULES_URI.format(**uri)))
        questions = await mcp.read_resource(QUESTIONS_URI.format(**uri))
        ctx.data["questions"] = resource_data(questions)


station = StandardsStation()
