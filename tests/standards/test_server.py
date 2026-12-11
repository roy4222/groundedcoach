"""D4 經主 MCP server 讀規則、題目、出處總表。

主 server 一律用 D1a 的 build_main()：它掃 src/groundedcoach/mcp/servers/，
把 standards.py 用 namespace=standards 掛上。另有一條經 `python -m groundedcoach.mcp
--transport stdio` 啟動、用官方 SDK client 讀的測試。
URI 一律從命名表正本 contracts/mcp/standards.json（C1g）取，不在這裡另寫一份。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastmcp import Client
from mcp.types import TextResourceContents

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp.servers import standards as standards_server

FIX_DIR = Path(__file__).parent / "fixtures" / "exercises"
REAL = ("bicep_curl", "squat")
KINDS = ("rules", "questions", "sources")
CONTRACT = json.loads((REPO_ROOT / "contracts" / "mcp" / "standards.json").read_text("utf-8"))
# 種類（rules／questions／sources）→ 掛載後的 URI 模板，例 gc://standards/rules/{exercise}
MOUNTED = {r["mounted_uri"].split("/")[3]: r["mounted_uri"] for r in CONTRACT["resources"]}


def _uri(kind: str, exercise: str) -> str:
    return MOUNTED[kind].format(exercise=exercise)


@pytest.fixture
def env(monkeypatch, tmp_path):
    """主 server 用套件自己的 servers/；執行產物（稽核等）寫到暫存資料夾。

    回傳 set_exercises(dir)：把 GC_EXERCISES_DIR 指到別的動作資料夾；不呼叫就是 repo 的 exercises/。
    """
    for var in ("GC_MCP_SERVERS_DIR", "GC_EXERCISES_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    return lambda d: monkeypatch.setenv("GC_EXERCISES_DIR", str(d))


def _read(*uris: str) -> list[dict[str, Any]]:
    async def go():
        async with Client(build_main()) as c:
            out = []
            for uri in uris:
                res = await c.read_resource(uri)
                content = res[0]
                assert isinstance(content, TextResourceContents)
                assert content.mime_type == "application/json"
                out.append(json.loads(content.text))
            return out

    return anyio.run(go)


def _read_error(uri: str) -> str:
    async def go():
        async with Client(build_main()) as c:
            with pytest.raises(Exception) as e:  # noqa: B017  SDK 版本間例外類名不同，只看訊息
                await c.read_resource(uri)
            return str(e.value)

    return anyio.run(go)


def test_names_match_the_contract(env):
    """命名表 C1g：namespace、掛載前後的 URI、沒有工具也沒有 prompt。"""
    assert standards_server.NAMESPACE == CONTRACT["namespace"] == "standards"
    assert sorted(MOUNTED) == sorted(KINDS)
    assert all(r["template"] for r in CONTRACT["resources"])
    assert CONTRACT["tools"] == [] and CONTRACT["prompts"] == []

    async def local_templates():
        async with Client(standards_server.server) as c:
            return sorted(t.uri_template for t in await c.list_resource_templates())

    assert anyio.run(local_templates) == sorted(r["local_uri"] for r in CONTRACT["resources"])

    comp = anyio.run(list_components, build_main())
    ns = comp["namespaces"]["standards"]
    assert ns["sources"] == ["standards.py"]
    assert (ns["tools"], ns["resources"], ns["templates"], ns["prompts"]) == (0, 0, 3, 0)
    mounted = sorted(t["uri_template"] for t in comp["templates"] if t["namespace"] == "standards")
    assert mounted == sorted(r["mounted_uri"] for r in CONTRACT["resources"])


@pytest.mark.parametrize("exercise", REAL)
def test_read_rules_questions_sources_for_curl_and_squat(env, exercise):
    rules, questions, sources = _read(*(_uri(k, exercise) for k in KINDS))
    raw = json.loads((EXERCISES_DIR / exercise / "rules.json").read_text(encoding="utf-8"))

    assert rules["exercise"] == exercise and rules["rules_version"] == raw["rules_version"]
    assert [r["rule_id"] for r in rules["rules"]] == [fc["id"] for fc in raw["form_checks"]]
    for r, fc in zip(rules["rules"], raw["form_checks"], strict=True):
        assert r["value"] == fc["value"]  # 不改門檻
        assert r["value_status"] == fc["value_status"]
        assert r["source"] == {"url": fc["source"], "read_at": fc["source_read_at"]}

    qpath = EXERCISES_DIR / exercise / "questions.json"  # 內容票（X5、D12a–d）加了才有
    raw_q = json.loads(qpath.read_text(encoding="utf-8"))["questions"] if qpath.exists() else []
    assert questions["exercise"] == exercise
    assert [q["question_id"] for q in questions["questions"]] == [q["id"] for q in raw_q]

    assert sources["exercise"] == exercise
    cited = {(s["url"], s["read_at"]) for s in sources["sources"]}
    assert cited == {(x["source"], x["source_read_at"]) for x in [*raw["form_checks"], *raw_q]}
    assert sorted(i for s in sources["sources"] for i in s["rule_ids"]) == sorted(
        fc["id"] for fc in raw["form_checks"]
    )
    assert sorted(i for s in sources["sources"] for i in s["question_ids"]) == sorted(
        q["id"] for q in raw_q
    )


def test_questions_through_mcp(env):
    env(FIX_DIR)
    (questions,) = _read(_uri("questions", "fixture_curl"))
    assert [(q["question_id"], q["type"]) for q in questions["questions"]] == [
        ("arm_visible", "noul"),
        ("upper_arm_swing", "choice"),
        ("control", "score"),
    ]
    assert questions["questions"][1]["maps_to_rule"] == "upper_arm_swing"
    assert questions["questions"][1]["source"]["read_at"] == "2026-10-29"


@pytest.mark.parametrize("kind", KINDS)
def test_rule_without_source_is_blocked_through_mcp(env, tmp_path, kind):
    exercises = tmp_path / "exercises"
    shutil.copytree(FIX_DIR / "fixture_curl", exercises / "fixture_curl")
    path = exercises / "fixture_curl" / "rules.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["form_checks"][1]["source"]
    path.write_text(json.dumps(data), encoding="utf-8")
    env(exercises)

    msg = _read_error(_uri(kind, "fixture_curl"))
    assert "form_checks[1](trunk_swing): missing source" in msg
    assert str(tmp_path) not in msg


def test_unknown_exercise_through_mcp(env):
    msg = _read_error(_uri("rules", "no_such_exercise"))
    assert "unknown exercise: no_such_exercise" in msg


def test_stdio_main_server_serves_curl_and_squat(tmp_path):
    """驗收 2：啟動主 MCP server（stdio），用官方 SDK client 讀彎舉、深蹲的三種 Resource。"""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    child_env = {
        k: v for k, v in os.environ.items() if k not in ("GC_MCP_SERVERS_DIR", "GC_EXERCISES_DIR")
    }
    child_env["GC_RUNS_DIR"] = str(tmp_path / "runs")
    child_env["GC_ENV_FILE"] = str(tmp_path / "no-such.env")  # 不讀本機 .env
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "groundedcoach.mcp", "--transport", "stdio"],
        env=child_env,
        cwd=str(REPO_ROOT),
    )

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tpl = await s.list_resource_templates()
                docs = {}
                for exercise in REAL:
                    for kind in KINDS:
                        res = await s.read_resource(_uri(kind, exercise))
                        content = res.contents[0]
                        assert isinstance(content, TextResourceContents)
                        docs[kind, exercise] = json.loads(content.text)
                return [t.uri_template for t in tpl.resource_templates], docs

    templates, docs = anyio.run(go)
    assert set(MOUNTED.values()) <= set(templates)
    for exercise in REAL:
        assert docs["rules", exercise]["rules"], exercise
        for r in docs["rules", exercise]["rules"]:
            assert r["source"]["url"].startswith("https://") and r["source"]["read_at"]
        assert docs["questions", exercise]["exercise"] == exercise
        assert docs["sources", exercise]["sources"]
