"""profile namespace（ROY-675 D5a 步驟 2）：經主 MCP server 存取使用者背景。"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import types

import anyio
import pytest
from fastmcp import Client

from groundedcoach.config import REPO_ROOT
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp.servers import profile as profile_server
from groundedcoach.schema.profile import USER_PROFILE_FIELDS
from groundedcoach.store.settings import StoreSettings
from tests.store._contract import (
    PLUGIN_TOOLS,
    all_files,
    contracts_copy,
    default_profile_example,
    env_for,
    plugin_present,
    profile_example,
)

PROFILE_TOOLS = {"profile_get": True, "profile_save": False}  # 掛載後的名字 → readOnlyHint


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    d = types.SimpleNamespace(
        data=tmp_path / "data",
        runs=tmp_path / "runs",
        contracts=contracts_copy(tmp_path / "contracts"),
    )
    monkeypatch.setenv("GC_DATA_DIR", str(d.data))
    monkeypatch.setenv("GC_RUNS_DIR", str(d.runs))
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(d.contracts))
    return d


def _calls(main, *calls):
    async def go():
        async with Client(main) as c:
            return [await c.call_tool(name, args, raise_on_error=False) for name, args in calls]

    return anyio.run(go)


def _text(res) -> str:
    return res.content[0].text


def _json(res):
    assert not res.is_error, _text(res)
    return json.loads(_text(res))


# ---- 驗收 12：真的掛上、唯讀／寫入標對、save 帶 audit=redact_args ------------------------


def test_profile_components_are_real_and_marked(dirs):
    out = subprocess.run(
        [sys.executable, "-m", "groundedcoach.mcp", "--list"],
        env=env_for(dirs.data, dirs.runs, dirs.contracts, GC_MCP_STUBS="on"),
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    listed = json.loads(out.stdout)
    tools = {t["name"]: t for t in listed["tools"]}
    for name, read_only in PROFILE_TOOLS.items():
        assert tools[name]["meta"]["stub"] is False, name
        assert tools[name]["annotations"]["readOnlyHint"] is read_only, name
    assert tools["profile_save"]["meta"]["audit"] == "redact_args"
    assert "audit" not in tools["profile_get"]["meta"]
    policy = "groundedcoach.store.policy"  # D5a3：模組到了就是真的，還沒到由假站頂著
    assert tools[PLUGIN_TOOLS[policy]]["meta"]["stub"] is (not plugin_present(policy))
    templates = {t["uri_template"]: t for t in listed["templates"]}
    assert templates["user://profile/{user_id}"]["meta"]["stub"] is False


# ---- 驗收 8、11：取回同一份、兩人不互蓋、沒填背景回預設 -----------------------------------


def test_save_then_get_and_two_users_do_not_overwrite(dirs):
    demo = profile_example("demo_novice", dirs.contracts)
    other = {**profile_example("demo_advanced", dirs.contracts), "nickname": "Other"}
    saved_demo, saved_other, got_demo, got_other = _calls(
        build_main(),
        ("profile_save", {"user_id": "demo", "profile": demo}),
        ("profile_save", {"user_id": "other_user", "profile": other}),
        ("profile_get", {"user_id": "demo"}),
        ("profile_get", {"user_id": "other_user"}),
    )
    assert _json(got_demo) == _json(saved_demo)
    assert _json(got_other) == _json(saved_other)
    assert _json(got_demo)["nickname"] == demo["nickname"]
    assert _json(got_other)["nickname"] == "Other"
    assert sorted(all_files(dirs.data)) == [
        "users/demo/.profile.lock",
        "users/demo/profile.json",
        "users/other_user/.profile.lock",
        "users/other_user/profile.json",
    ]


def test_new_user_gets_default_not_an_error(dirs):
    (res,) = _calls(build_main(), ("profile_get", {"user_id": "brand_new_user"}))
    got = _json(res)
    example = default_profile_example(dirs.contracts)
    assert got["is_default"] is True and got["level"] == "beginner" and got["injuries"] == []
    assert tuple(got) == USER_PROFILE_FIELDS
    # 合約的預設＝新手、無傷病、其他欄空；user_id 是誰就是誰，lang 跟後端的 GC_LANG
    assert {k: got[k] for k in got if k not in ("user_id", "lang")} == {
        k: example[k] for k in example if k not in ("user_id", "lang")
    }
    assert got["lang"] == StoreSettings().lang
    assert all_files(dirs.data) == []


def test_resource_template_reads_the_same_profile(dirs):
    demo = profile_example("demo_injured", dirs.contracts)
    main = build_main()

    async def go():
        async with Client(main) as c:
            saved = await c.call_tool("profile_save", {"user_id": "demo_injured", "profile": demo})
            res = await c.read_resource("user://profile/demo_injured")
            fresh = await c.read_resource("user://profile/nobody_here")
            return saved, res, fresh

    saved, res, fresh = anyio.run(go)
    assert json.loads(res[0].text) == json.loads(saved.content[0].text)
    assert json.loads(fresh[0].text)["is_default"] is True


# ---- 驗收 9：被擋的輸入回錯誤、指出欄位名、檔案沒被改 --------------------------------------


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"height_cm": -5}, "height_cm"),
        ({"level": "god"}, "level"),
        ({"favorite_food": "rice"}, "favorite_food"),
    ],
)
def test_bad_profile_is_a_tool_error_with_field_name(dirs, patch, field):
    demo = profile_example("demo_novice", dirs.contracts)
    first, bad, after = _calls(
        build_main(),
        ("profile_save", {"user_id": "demo", "profile": demo}),
        ("profile_save", {"user_id": "demo", "profile": {**demo, **patch}}),
        ("profile_get", {"user_id": "demo"}),
    )
    assert bad.is_error and field in _text(bad), _text(bad)
    assert _json(after) == _json(first)


def test_bad_user_id_is_a_tool_error_and_writes_nothing(dirs):
    demo = profile_example("demo_novice", dirs.contracts)
    results = _calls(
        build_main(),
        ("profile_save", {"user_id": "demo/x", "profile": demo}),
        ("profile_get", {"user_id": "../x"}),
    )
    assert all(r.is_error for r in results)
    assert all_files(dirs.data) == []


# ---- 驗收 13：個資不進稽核檔（先紅後綠） --------------------------------------------------

HAS_AUDIT = importlib.util.find_spec("groundedcoach.mcp.middleware") is not None and (
    importlib.util.find_spec("groundedcoach.mcp.middleware.audit") is not None
)
SECRETS = {"height_cm": 173.25, "weight_kg": 68.75, "nickname": "Zed Secret"}


def _audit_lines_for_save(dirs, monkeypatch, *, redact: bool) -> list[str]:
    if not redact:
        monkeypatch.setattr(profile_server, "SAVE_META", {})  # 拿掉 audit=redact_args
    servers = dirs.runs.parent / f"servers_{redact}"
    servers.mkdir()
    (servers / "profile.py").write_text(
        "from groundedcoach.mcp.servers import profile as _p\n"
        'NAMESPACE = "profile"\n'
        "server = _p.make_server()\n",
        encoding="utf-8",
    )
    audit = dirs.runs / "mcp_audit.jsonl"
    audit.unlink(missing_ok=True)
    profile = {**profile_example("demo_novice", dirs.contracts), **SECRETS}
    (res,) = _calls(
        build_main(servers_dir=servers),
        ("profile_save", {"user_id": "demo", "profile": profile}),
    )
    assert not res.is_error, _text(res)
    lines = [ln for ln in audit.read_text(encoding="utf-8").splitlines() if "profile_save" in ln]
    assert len(lines) == 1, lines
    return lines


@pytest.mark.skipif(not HAS_AUDIT, reason="D1a 步驟 2（稽核 middleware）還沒合併")
def test_personal_data_stays_out_of_the_audit_file(dirs, monkeypatch):
    with monkeypatch.context() as m:
        red = _audit_lines_for_save(dirs, m, redact=False)[0]
    assert all(str(v) in red for v in SECRETS.values()), red  # 紅：沒標就看得到身高體重
    green = _audit_lines_for_save(dirs, monkeypatch, redact=True)[0]
    print(f"audit row: {green}")
    row = json.loads(green)
    assert row["name"] == "profile_save"
    assert not any(str(v) in green for v in SECRETS.values()), green  # 綠：grep 不到值
    assert "profile" in json.dumps(row["args"]) and "user_id" in json.dumps(row["args"])


def test_components_listed_in_process(dirs):
    comp = anyio.run(list_components, build_main())
    tools = {t["name"]: t for t in comp["tools"]}
    for name, read_only in PROFILE_TOOLS.items():
        assert tools[name]["annotations"]["readOnlyHint"] is read_only
    assert tools["profile_save"]["meta"]["audit"] == "redact_args"
    assert "user://profile/{user_id}" in {t["uri_template"] for t in comp["templates"]}
