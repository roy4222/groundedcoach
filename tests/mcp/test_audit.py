"""ROY-663 步驟 2：主 server 的稽核 middleware（驗收第 6、8、9、10 條）。

經主 server 呼叫掛載的子 server；不 mock middleware，讀真的稽核檔。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import anyio
import pytest
from fastmcp import Client

from groundedcoach.mcp import build_main
from groundedcoach.mcp.settings import McpSettings

FIELDS = ["ts", "kind", "name", "args", "ok", "ms", "namespace", "job_id"]

EXTRA = """

@server.tool(annotations={"readOnlyHint": True})
def fail(key: str) -> str:
    raise ValueError("boom " + key)


@server.tool(annotations={"readOnlyHint": True})
def look(image: str, note: str = "") -> int:
    return len(image)


@server.tool(annotations={"readOnlyHint": False}, meta={"audit": "redact_args"})
def save_profile(name: str, birthday: str) -> str:
    return "saved"
"""

IMAGE = "data:image/jpeg;base64," + "/9j/4AAQSkZJRgABAQ" * 50


@pytest.fixture
def setup(tmp_path, servers_dir, make_server):
    make_server(servers_dir, "alpha.py", "alpha", extra=EXTRA)
    runs = tmp_path / "runs"
    main = build_main(settings=McpSettings(servers_dir=servers_dir, runs_dir=runs))
    return main, runs / "mcp_audit.jsonl"


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_tool_resource_prompt_each_leave_one_row(setup):
    main, audit = setup

    async def go():
        async with Client(main) as c:
            await c.call_tool("alpha_lookup", {"key": "squat"}, meta={"job_id": "job-42"})
            await c.read_resource("gc://alpha/rules/bicep_curl")
            await c.get_prompt("alpha_decision_question", {"topic": "depth"})

    anyio.run(go)
    print(audit.read_text(encoding="utf-8"))
    rows = _rows(audit)
    assert len(rows) == 3
    assert all(list(r) == FIELDS for r in rows)
    assert [(r["kind"], r["name"], r["namespace"]) for r in rows] == [
        ("tool", "alpha_lookup", "alpha"),
        ("resource", "gc://alpha/rules/bicep_curl", "alpha"),
        ("prompt", "alpha_decision_question", "alpha"),
    ]
    assert rows[0]["args"] == {"key": "squat"} and rows[2]["args"] == {"topic": "depth"}
    assert [r["job_id"] for r in rows] == ["job-42", None, None]
    assert all(r["ok"] is True and isinstance(r["ms"], (int, float)) and r["ms"] >= 0 for r in rows)


def test_failing_calls_still_leave_a_row_with_ok_false(setup):
    main, audit = setup

    async def go():
        async with Client(main) as c:
            bad = await c.call_tool("alpha_fail", {"key": "k"}, raise_on_error=False)
            try:
                await c.read_resource("source://alpha/no-such")
                resource_err = None
            except Exception as e:  # noqa: BLE001 - 只確認 client 有收到錯誤
                resource_err = e
            after = await c.call_tool("alpha_lookup", {"key": "k"})
            return bad, resource_err, after

    bad, resource_err, after = anyio.run(go)
    assert bad.is_error and resource_err is not None and not after.is_error
    rows = _rows(audit)
    assert [(r["name"], r["ok"]) for r in rows] == [
        ("alpha_fail", False),
        ("source://alpha/no-such", False),
        ("alpha_lookup", True),
    ]


def test_image_args_are_redacted(setup):
    main, audit = setup

    async def go():
        async with Client(main) as c:
            await c.call_tool("alpha_look", {"image": IMAGE, "note": "front view"})
            await c.call_tool("alpha_look", {"image": "/9j/" + "A" * 100})

    anyio.run(go)
    rows = _rows(audit)
    assert [r["args"] for r in rows] == ["<redacted:image>", "<redacted:image>"]
    text = audit.read_text(encoding="utf-8")
    assert "base64" not in text and "/9j/" not in text


def test_redact_args_meta_keeps_only_keys(setup):
    main, audit = setup

    async def go():
        async with Client(main) as c:
            await c.call_tool("alpha_save_profile", {"name": "王小明", "birthday": "2000-01-01"})

    anyio.run(go)
    (row,) = _rows(audit)
    assert row["args"] == ["birthday", "name"]
    assert "王小明" not in audit.read_text(encoding="utf-8")


CHILD = """
import sys
from pathlib import Path

import anyio
from fastmcp import Client

from groundedcoach.mcp import build_main
from groundedcoach.mcp.settings import McpSettings

servers, runs, tag = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
main = build_main(settings=McpSettings(servers_dir=servers, runs_dir=runs))


async def go():
    async with Client(main) as c:
        for i in range(100):
            await c.call_tool("alpha_lookup", {"key": f"{tag}-{i}-" + "x" * 500})


anyio.run(go)
"""


def test_two_processes_100_calls_each_no_torn_lines(tmp_path, servers_dir, make_server):
    make_server(servers_dir, "alpha.py", "alpha")
    runs = tmp_path / "runs"
    procs = [
        subprocess.Popen([sys.executable, "-c", CHILD, str(servers_dir), str(runs), tag])
        for tag in ("A", "B")
    ]
    assert all(p.wait(timeout=180) == 0 for p in procs)
    rows = _rows(runs / "mcp_audit.jsonl")  # 撕裂的行在這裡就 json 解析失敗
    assert len(rows) == 200
    keys = sorted(r["args"]["key"].split("-x")[0].rsplit("-", 1)[0] for r in rows)
    assert keys == ["A"] * 100 + ["B"] * 100
    assert all(r["args"]["key"].endswith("x" * 500) for r in rows)
