"""一次真呼叫的冒煙測試（X16，ROY-665）。

    GC_ENV_FILE=<環境檔> uv run python -m groundedcoach.llm.smoke --role coach
    uv run python -m groundedcoach.llm.smoke --role rewrite --fake   # 不打網路

印出模型回的 JSON（已通過 schema），再印 runs/llm_calls.jsonl 裡這次的那一列（金鑰由程式從
環境變數載入，不印；紀錄列寫入前會被守門擋掉任何金鑰字串）。結束碼：0 成功；2 呼叫或設定失敗。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.llm.client import make_client
from groundedcoach.llm.settings import JSON_ROLES

_FACTS = {
    "exercise": "bicep_curl",
    "reps_counted": 4,
    "reps_rejected": 1,
    "flagged_rule": {"rule_id": "trunk_swing", "rep": 2, "trunk_swing_deg": 12.0, "limit": 10},
}

SCHEMAS: dict[str, dict] = {
    "coach": {
        "type": "object",
        "additionalProperties": False,
        "required": ["overview", "tip"],
        "properties": {"overview": {"type": "string"}, "tip": {"type": "string"}},
    },
    "rewrite": {
        "type": "object",
        "additionalProperties": False,
        "required": ["text"],
        "properties": {"text": {"type": "string"}},
    },
}

MESSAGES: dict[str, list[dict]] = {
    "coach": [
        {
            "role": "system",
            "content": "You are a fitness coach. Reply with JSON only. Use only the facts given; "
            "do not invent numbers, rule ids or rest times.",
        },
        {
            "role": "user",
            "content": "Facts:\n"
            + json.dumps(_FACTS)
            + "\nWrite a one-sentence overview and one tip.",
        },
    ],
    "rewrite": [
        {
            "role": "system",
            "content": "Rewrite the blocked sentence so it only states the given facts. "
            "Reply with JSON only.",
        },
        {
            "role": "user",
            "content": "Blocked: 'Keep your elbow at 170-180 degrees.' Reason: the number 170-180 "
            "is not in the evidence. Evidence: rep 2 trunk swing 12 degrees (limit 10).",
        },
    ],
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m groundedcoach.llm.smoke", description=__doc__)
    ap.add_argument("--role", choices=JSON_ROLES, default="coach")
    ap.add_argument("--fake", action="store_true", help="FakeClient，不打網路")
    args = ap.parse_args(argv)

    settings = load_settings()
    try:
        client = make_client(settings, fake=args.fake, role=args.role)
        res = asyncio.run(
            client.achat_json(
                MESSAGES[args.role],
                role=args.role,
                schema=SCHEMAS[args.role],
                session_id=None,
                prompt_ref=f"x16_smoke_{args.role}_v1",
            )
        )
    except GCError as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res.data, ensure_ascii=False, indent=1))
    rows = [r for r in client.logger.read_all() if r["call_id"] == res.call_id]
    print(f"# {client.logger.path}")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
