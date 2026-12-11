"""D4 經 MCP 讀規則、題目、出處總表。

子 server 用 namespace=standards 真的 mount 到一個主 server 上，fastmcp.Client 讀掛載後的 URI
（命名表 C1g：gc://standards/{rules,questions,sources}/{exercise}）。
ROY-663（主 server 的 build_main）合併後，這裡改成經 build_main() 讀。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastmcp import Client, FastMCP
from mcp.types import TextResourceContents

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.mcp.servers import standards as standards_server

FIX_DIR = Path(__file__).parent / "fixtures" / "exercises"
REAL = ("bicep_curl", "squat")
TEMPLATES = [
    "gc://standards/questions/{exercise}",
    "gc://standards/rules/{exercise}",
    "gc://standards/sources/{exercise}",
]


def _main(sub: FastMCP) -> FastMCP:
    main = FastMCP("test-main")
    main.mount(sub, namespace=standards_server.NAMESPACE)
    return main


def _read(sub: FastMCP, *uris: str) -> list[dict[str, Any]]:
    async def go():
        async with Client(_main(sub)) as c:
            out = []
            for uri in uris:
                res = await c.read_resource(uri)
                content = res[0]
                assert isinstance(content, TextResourceContents)
                assert content.mime_type == "application/json"
                out.append(json.loads(content.text))
            return out

    return anyio.run(go)


def _read_error(sub: FastMCP, uri: str) -> str:
    async def go():
        async with Client(_main(sub)) as c:
            with pytest.raises(Exception) as e:  # noqa: B017  SDK 版本間例外類名不同，只看訊息
                await c.read_resource(uri)
            return str(e.value)

    return anyio.run(go)


@pytest.fixture
def real_dir(monkeypatch):
    """模組層的 server 每次讀都看 settings：沒設 GC_EXERCISES_DIR 就是 repo 的 exercises/。"""
    monkeypatch.delenv("GC_EXERCISES_DIR", raising=False)
    return EXERCISES_DIR


def test_namespace_and_mounted_templates():
    assert standards_server.NAMESPACE == "standards"

    async def go():
        async with Client(_main(standards_server.server)) as c:
            tpl = await c.list_resource_templates()
            tools = await c.list_tools()
            return sorted(t.uri_template for t in tpl), tools

    templates, tools = anyio.run(go)
    assert templates == TEMPLATES
    assert tools == []  # 只有 Resource：沒有工具，也就沒有寫入的路


@pytest.mark.parametrize("exercise", REAL)
def test_read_rules_questions_sources_for_curl_and_squat(real_dir, exercise):
    rules, questions, sources = _read(
        standards_server.server,
        f"gc://standards/rules/{exercise}",
        f"gc://standards/questions/{exercise}",
        f"gc://standards/sources/{exercise}",
    )
    raw = json.loads((real_dir / exercise / "rules.json").read_text(encoding="utf-8"))

    assert rules["exercise"] == exercise and rules["rules_version"] == raw["rules_version"]
    assert [r["rule_id"] for r in rules["rules"]] == [fc["id"] for fc in raw["form_checks"]]
    for r, fc in zip(rules["rules"], raw["form_checks"], strict=True):
        assert r["value"] == fc["value"]  # 不改門檻
        assert r["value_status"] == fc["value_status"]
        assert r["source"] == {"url": fc["source"], "read_at": fc["source_read_at"]}

    assert questions["exercise"] == exercise and isinstance(questions["questions"], list)

    assert sources["exercise"] == exercise
    cited = {(s["url"], s["read_at"]) for s in sources["sources"]}
    assert cited == {(fc["source"], fc["source_read_at"]) for fc in raw["form_checks"]}
    assert sorted(i for s in sources["sources"] for i in s["rule_ids"]) == sorted(
        fc["id"] for fc in raw["form_checks"]
    )


def test_questions_through_mcp():
    (questions,) = _read(
        standards_server.make_server(FIX_DIR), "gc://standards/questions/fixture_curl"
    )
    assert [(q["question_id"], q["type"]) for q in questions["questions"]] == [
        ("arm_visible", "noul"),
        ("upper_arm_swing", "choice"),
        ("control", "score"),
    ]
    assert questions["questions"][1]["maps_to_rule"] == "upper_arm_swing"
    assert questions["questions"][1]["source"]["read_at"] == "2026-10-29"


def test_module_server_follows_gc_exercises_dir(monkeypatch):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(FIX_DIR))
    (rules,) = _read(standards_server.server, "gc://standards/rules/fixture_curl")
    assert [r["rule_id"] for r in rules["rules"]] == ["upper_arm_swing", "trunk_swing"]


@pytest.mark.parametrize("kind", ["rules", "questions", "sources"])
def test_rule_without_source_is_blocked_through_mcp(tmp_path, kind):
    shutil.copytree(FIX_DIR / "fixture_curl", tmp_path / "fixture_curl")
    path = tmp_path / "fixture_curl" / "rules.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["form_checks"][1]["source"]
    path.write_text(json.dumps(data), encoding="utf-8")

    msg = _read_error(standards_server.make_server(tmp_path), f"gc://standards/{kind}/fixture_curl")
    assert "form_checks[1](trunk_swing): missing source" in msg
    assert str(tmp_path) not in msg


def test_unknown_exercise_through_mcp(real_dir):
    msg = _read_error(standards_server.server, "gc://standards/rules/no_such_exercise")
    assert "unknown exercise: no_such_exercise" in msg
