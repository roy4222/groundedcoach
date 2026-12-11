"""session namespace（ROY-675 D5a 步驟 1）：經主 MCP server 呼叫，資料真的落檔、重啟拿得回來。"""

from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

import anyio
import pytest
from fastmcp import Client, FastMCP
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from groundedcoach import contracts
from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp.servers import session as session_server
from groundedcoach.schema import REP_ROW_FIELDS
from tests.store._contract import (
    FIXTURES,
    MIDTERM_SESSION_ID,
    PLUGIN_TOOLS,
    all_files,
    contracts_copy,
    env_for,
    plugin_present,
    runs_with_midterm_session,
    sample_report,
    sha256_json,
)

SESSION_TOOLS = {
    "session_get_session": True,
    "session_get_rep_table": True,
    "session_save_report": False,
    "session_get_report": True,
    "session_list": True,
}  # 掛載後的名字 → readOnlyHint


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    d = types.SimpleNamespace(
        data=tmp_path / "data",
        runs=runs_with_midterm_session(tmp_path / "runs"),
        contracts=contracts_copy(tmp_path / "contracts"),
    )
    monkeypatch.setenv("GC_DATA_DIR", str(d.data))
    monkeypatch.setenv("GC_RUNS_DIR", str(d.runs))
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(d.contracts))
    return d


def _calls(main: FastMCP, *calls: tuple[str, dict]) -> list:
    async def go():
        async with Client(main) as c:
            return [await c.call_tool(name, args, raise_on_error=False) for name, args in calls]

    return anyio.run(go)


def _text(res) -> str:
    return res.content[0].text


def _json(res):
    assert not res.is_error, _text(res)
    return json.loads(_text(res))


# ---- 驗收 1、5：真的工具掛上了，唯讀／寫入標對；names check MATCH ------------------------


def test_list_shows_real_session_tools_with_read_only_marks(dirs):
    out = subprocess.run(
        [sys.executable, "-m", "groundedcoach.mcp", "--list"],
        env=env_for(dirs.data, dirs.runs, dirs.contracts, GC_MCP_STUBS="on"),
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    tools = {t["name"]: t for t in json.loads(out.stdout)["tools"]}
    for name, read_only in SESSION_TOOLS.items():
        assert tools[name]["meta"]["stub"] is False, name  # 假站讓位＝真的
        assert tools[name]["annotations"]["readOnlyHint"] is read_only, name
    # 加掛工具：模組到了就是真的，還沒到由 D1c 的假站頂著（D5b1、D5a3）
    for module, name in PLUGIN_TOOLS.items():
        if name.startswith("session_"):
            assert tools[name]["meta"]["stub"] is (not plugin_present(module)), name


def test_names_check_matches(dirs):
    out = subprocess.run(
        [sys.executable, "scripts/mcp_names_check.py"],
        env=env_for(dirs.data, dirs.runs, dirs.contracts, GC_MCP_STUBS="on"),
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=120,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert "names: MATCH" in out.stdout
    stubbed = [line.split()[-1] for line in out.stdout.splitlines() if line.startswith("  stub ")]
    assert not set(SESSION_TOOLS) & set(stubbed)


# ---- 驗收 2：存 → 重啟程序 → 取回，sha256 相同 ------------------------------------------


def _stdio(env: dict, calls: list[tuple[str, dict]]) -> list:
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "groundedcoach.mcp", "--transport", "stdio"], env=env
    )

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return [await s.call_tool(name, args) for name, args in calls]

    return anyio.run(go)


def test_report_survives_a_restart_with_same_sha256(dirs):
    env = env_for(dirs.data, dirs.runs, dirs.contracts, GC_MCP_STUBS="off")
    report = sample_report("demo_novice", MIDTERM_SESSION_ID, flagged=("trunk_swing",))
    (saved,) = _stdio(
        env,
        [
            (
                "session_save_report",
                {"user_id": "demo_novice", "session_id": MIDTERM_SESSION_ID, "report": report},
            )
        ],
    )
    assert not saved.is_error, saved.content[0].text
    on_disk = dirs.data / "users" / "demo_novice" / "reports" / f"{MIDTERM_SESSION_ID}.json"
    assert on_disk.is_file()
    (got,) = _stdio(env, [("session_get_report", {"session_id": MIDTERM_SESSION_ID})])  # 新程序
    assert not got.is_error, got.content[0].text
    before, after = sha256_json(report), sha256_json(json.loads(got.content[0].text))
    print(f"sha256 before={before} after={after}")
    assert before == after == sha256_json(json.loads(saved.content[0].text))


# ---- 驗收 4：會被擋的輸入回錯誤、不寫檔；不存在的 session 之後照常 -----------------------


def test_bad_inputs_are_errors_and_write_nothing(dirs):
    good = sample_report("demo_novice", "s1")
    image = {**good, "summary": "data:image/jpeg;base64,/9j/4AAQSkZJRg=="}
    results = _calls(
        build_main(),
        ("session_save_report", {"user_id": "demo_novice", "session_id": "../x", "report": good}),
        ("session_save_report", {"user_id": "demo/novice", "session_id": "s1", "report": good}),
        ("session_save_report", {"user_id": "Demo_Novice", "session_id": "s1", "report": good}),
        ("session_save_report", {"user_id": "demo_novice", "session_id": "s1", "report": image}),
        (
            "session_save_report",
            {"user_id": "demo_novice", "session_id": "s2", "report": good},  # 報告寫的是 s1
        ),
        ("session_get_report", {"session_id": "../x"}),
        ("session_get_session", {"session_id": "../x"}),
        ("session_list", {"user_id": "../x"}),
    )
    texts = [_text(r) for r in results]
    assert all(r.is_error for r in results), texts
    assert "invalid session_id '../x'" in texts[0]
    assert "user_id" in texts[1] and "user_id" in texts[2]
    assert "base64 image data not allowed at $.summary" in texts[3]
    assert "report.session_id" in texts[4]
    assert all_files(dirs.data) == []  # 一個檔都沒寫


def test_unknown_session_then_next_call_still_works(dirs):
    nope, report_nope, after = _calls(
        build_main(),
        ("session_get_session", {"session_id": "nope"}),
        ("session_get_report", {"session_id": "nope"}),
        ("session_get_rep_table", {"session_id": MIDTERM_SESSION_ID}),
    )
    assert nope.is_error and "session not found: nope" in _text(nope)
    assert report_nope.is_error and "session not found: nope" in _text(report_nope)
    assert len(_json(after)) == 3


def test_session_without_report_says_report_not_found(dirs):
    (res,) = _calls(build_main(), ("session_get_report", {"session_id": MIDTERM_SESSION_ID}))
    assert res.is_error and f"report not found: {MIDTERM_SESSION_ID}" in _text(res)


def test_session_with_embedded_image_is_refused(dirs):
    bad = json.loads((FIXTURES / "session_sample.json").read_text(encoding="utf-8"))
    bad["session_id"] = "with-image"
    bad["source"]["path_or_url"] = "data:image/png;base64,iVBORw0KGgo="
    (dirs.runs / "sessions" / "with-image.json").write_text(json.dumps(bad), encoding="utf-8")
    (res,) = _calls(build_main(), ("session_get_session", {"session_id": "with-image"}))
    assert res.is_error and "base64 image data not allowed" in _text(res)


# ---- 驗收 6：期中兩個工具的行為不變（tests/test_mcp_server.py:64-86） --------------------


def test_midterm_tools_return_the_same_content(dirs):
    expected = json.loads((FIXTURES / "session_sample.json").read_text(encoding="utf-8"))
    sess, reps = _calls(
        build_main(),
        ("session_get_session", {"session_id": MIDTERM_SESSION_ID}),
        ("session_get_rep_table", {"session_id": MIDTERM_SESSION_ID}),
    )
    assert _json(sess) == expected
    rows = _json(reps)
    assert rows == expected["reps"] and len(rows) == 3
    # 同期中測試（tests/test_mcp_server.py）：前 18 欄相同，D13 起新增的欄（metrics）可以沒有
    assert all(tuple(r)[:18] == REP_ROW_FIELDS[:18] for r in rows)
    assert all(set(r) <= set(REP_ROW_FIELDS) for r in rows)


def test_midterm_read_tools_do_not_touch_runs_sessions(dirs):
    # 期中 tests/test_mcp_server.py 的 test_audit_readonly：讀取工具不改 runs/sessions 的檔（ROY-685）
    sessions = dirs.runs / "sessions"

    def snapshot():
        return {p.name: p.stat().st_mtime_ns for p in sessions.iterdir()}

    before = snapshot()
    sess, reps = _calls(
        build_main(),
        ("session_get_session", {"session_id": MIDTERM_SESSION_ID}),
        ("session_get_rep_table", {"session_id": MIDTERM_SESSION_ID}),
    )
    assert not sess.is_error and not reps.is_error
    assert snapshot() == before


# ---- 報告的歸屬、重存、列表 -------------------------------------------------------------


def test_another_users_session_is_refused(dirs):
    mine = sample_report("demo_novice", "s1")
    theirs = sample_report("demo_advanced", "s1")
    first, second, got = _calls(
        build_main(),
        ("session_save_report", {"user_id": "demo_novice", "session_id": "s1", "report": mine}),
        ("session_save_report", {"user_id": "demo_advanced", "session_id": "s1", "report": theirs}),
        ("session_get_report", {"session_id": "s1"}),
    )
    assert not first.is_error
    assert second.is_error and "屬於別的使用者" in _text(second)
    assert _json(got) == mine
    assert not (dirs.data / "users" / "demo_advanced").exists()


def test_session_file_owner_wins(dirs):
    session = json.loads((FIXTURES / "session_sample.json").read_text(encoding="utf-8"))
    session.update(session_id="owned", user_id="demo_injured")
    (dirs.runs / "sessions" / "owned.json").write_text(json.dumps(session), encoding="utf-8")
    report = sample_report("demo_novice", "owned")
    (res,) = _calls(
        build_main(),
        (
            "session_save_report",
            {"user_id": "demo_novice", "session_id": "owned", "report": report},
        ),
    )
    assert res.is_error and "屬於別的使用者" in _text(res)
    assert all_files(dirs.data) == []


def test_resave_replaces_report_without_a_second_index_row(dirs):
    v1 = sample_report("demo_novice", "s1")
    v2 = {**v1, "summary": "second version"}
    (first,) = _calls(
        build_main(),
        ("session_save_report", {"user_id": "demo_novice", "session_id": "s1", "report": v1}),
    )
    assert not first.is_error
    owner_file = dirs.data / "session_owners" / "s1.json"
    earlier = "2026-12-01T08:00:00+00:00"  # 假裝第一次是更早存的
    owner_file.write_text(
        json.dumps({**json.loads(owner_file.read_text(encoding="utf-8")), "claimed_at": earlier}),
        encoding="utf-8",
    )
    _, got, listed = _calls(
        build_main(),
        ("session_save_report", {"user_id": "demo_novice", "session_id": "s1", "report": v2}),
        ("session_get_report", {"session_id": "s1"}),
        ("session_list", {"user_id": "demo_novice"}),
    )
    assert _json(got)["summary"] == "second version"
    rows = _json(listed)["sessions"]
    assert [r["session_id"] for r in rows] == ["s1"]
    assert rows[0]["created_at"] == earlier  # 沒有 session 檔：用第一次存的時間，重存不跳到最新


def _session_file(runs: Path, sid: str, created_at: str, exercise: str = "bicep_curl") -> None:
    session = json.loads((FIXTURES / "session_sample.json").read_text(encoding="utf-8"))
    session.update(session_id=sid, created_at=created_at, user_id="demo_novice", exercise=exercise)
    (runs / "sessions" / f"{sid}.json").write_text(json.dumps(session), encoding="utf-8")


def test_list_is_newest_first_with_workout_date_and_set_index(dirs):
    plan = [  # 存的順序故意和時間順序不同
        ("d2-curl-b", "2026-12-09T10:20:00+08:00", "bicep_curl"),
        ("d1-curl-a", "2026-12-08T10:00:00+08:00", "bicep_curl"),
        ("d2-curl-a", "2026-12-09T10:00:00+08:00", "bicep_curl"),
        ("d2-squat-a", "2026-12-09T10:10:00+08:00", "goblet_squat"),
    ]
    calls = []
    for sid, created_at, exercise in plan:
        _session_file(dirs.runs, sid, created_at, exercise)
        report = {
            **sample_report("demo_novice", sid, flagged=("trunk_swing",)),
            "exercise": exercise,
        }
        calls.append(
            ("session_save_report", {"user_id": "demo_novice", "session_id": sid, "report": report})
        )
    assert not any(r.is_error for r in _calls(build_main(), *calls))
    full, two, empty, bad_limit = _calls(
        build_main(),
        ("session_list", {"user_id": "demo_novice"}),
        ("session_list", {"user_id": "demo_novice", "limit": 2}),
        ("session_list", {"user_id": "nobody_yet"}),
        ("session_list", {"user_id": "demo_novice", "limit": 0}),
    )
    rows = _json(full)["sessions"]
    sample = json.loads((FIXTURES / "session_sample.json").read_text(encoding="utf-8"))
    assert sample["summary"]["reps_counted"] != len(sample_report("x", "y")["reps"])
    assert [r["session_id"] for r in rows] == ["d2-curl-b", "d2-squat-a", "d2-curl-a", "d1-curl-a"]
    by_id = {r["session_id"]: r for r in rows}
    assert by_id["d2-curl-b"]["set_index"] == 2 and by_id["d2-curl-a"]["set_index"] == 1
    assert by_id["d2-squat-a"]["set_index"] == 1 and by_id["d1-curl-a"]["set_index"] == 1
    assert by_id["d2-curl-b"]["workout_date"] == "2026-12-09"
    assert by_id["d1-curl-a"] == {
        "session_id": "d1-curl-a",
        "created_at": "2026-12-08T10:00:00+08:00",
        "workout_date": "2026-12-08",
        "exercise": "bicep_curl",
        "set_index": 1,
        "reps_counted": sample["summary"]["reps_counted"],  # 取自 session，不是報告的 reps 筆數
        "top_errors": ["trunk_swing"],
        "report_available": True,
    }
    assert [r["session_id"] for r in _json(two)["sessions"]] == ["d2-curl-b", "d2-squat-a"]
    assert _json(empty) == {"user_id": "nobody_yet", "sessions": []}  # 沒有資料不是錯誤
    assert bad_limit.is_error


def test_list_rows_match_contract_history_when_exported(dirs):
    _session_file(dirs.runs, "s1", "2026-12-09T10:00:00+08:00")
    report = sample_report("demo_novice", "s1", flagged=("trunk_swing",))
    _, listed = _calls(
        build_main(),
        ("session_save_report", {"user_id": "demo_novice", "session_id": "s1", "report": report}),
        ("session_list", {"user_id": "demo_novice"}),
    )
    assert contracts.validate("history", _json(listed), contracts_dir=dirs.contracts) == []


# ---- 加掛模組：存在才載入 --------------------------------------------------------------


def test_plugins_register_only_when_present(monkeypatch):
    calls = []

    def register(server):
        calls.append(server)

        @server.tool(annotations={"readOnlyHint": True})
        def weekly_stats(user_id: str) -> dict:
            return {"weeks": []}

    plugin = types.ModuleType("groundedcoach.store.weekly")
    plugin.register = register
    monkeypatch.setitem(sys.modules, "groundedcoach.store.weekly", plugin)
    monkeypatch.setitem(sys.modules, "groundedcoach.store.rest", None)  # 當作還沒有：import 失敗
    server = session_server.make_server()
    assert len(calls) == 1 and calls[0] is server
    names = {t.name for t in anyio.run(server.list_tools)}
    assert "weekly_stats" in names and "rest_advice" not in names  # rest 不在：跳過

    monkeypatch.setitem(sys.modules, "groundedcoach.store.weekly", types.ModuleType("x"))
    with pytest.raises(GCError, match="沒有 register"):
        session_server.make_server()


def test_session_components_through_list_components(dirs):
    comp = anyio.run(list_components, build_main())
    tools = {t["name"]: t for t in comp["tools"]}
    for name, read_only in SESSION_TOOLS.items():
        assert tools[name]["annotations"]["readOnlyHint"] is read_only
    for module, name in PLUGIN_TOOLS.items():  # 假站關著（tests/mcp/conftest.py）：缺的就是缺
        if name.startswith("session_"):
            assert (name in tools) is plugin_present(module), name


# ---- 公開介面（D1e 的 ReportStore 這樣呼叫） ---------------------------------------------


def test_public_functions_used_by_d1e(dirs):
    """D1e：save_report(user_id, session_id, report)；get_report 找不到要是 LookupError（→ 404）。"""
    from groundedcoach.store.sessions import NotFound, get_report, save_report

    report = sample_report("demo", "job-s1")
    assert save_report("demo", "job-s1", report) == report
    assert get_report("job-s1") == report
    for missing in ("nope", "../x", "a.b"):
        with pytest.raises(LookupError):
            get_report(missing)
    with pytest.raises(NotFound, match="session not found: nope"):
        get_report("nope")
    with pytest.raises(GCError, match="invalid session_id"):  # 寫入時格式不對是錯誤，不是找不到
        save_report("demo", "../x", report)


# ---- 自查補的邊界：壞資料回 GCError、被擋不佔位 ------------------------------------------


def test_unserializable_report_is_refused_before_claiming_the_session(dirs):
    from groundedcoach.store.sessions import save_report

    bad = {**sample_report("demo", "nan-s"), "meta": {"tempo": float("nan")}}
    with pytest.raises(GCError, match="JSON"):
        save_report("demo", "nan-s", bad)
    assert all_files(dirs.data) == []  # 沒有佔下這組：別人之後照樣存得進來
    good = sample_report("demo_novice", "nan-s")
    assert save_report("demo_novice", "nan-s", good) == good


def test_owner_row_without_claimed_at_or_with_bad_user_id(dirs):
    from groundedcoach.store.sessions import NotFound, get_report, save_report

    owners = dirs.data / "session_owners"
    owners.mkdir(parents=True)
    (owners / "old.json").write_text(json.dumps({"user_id": "demo"}), encoding="utf-8")
    report = sample_report("demo", "old")
    assert save_report("demo", "old", report) == report  # 舊格式的主人列：補上 claimed_at
    assert get_report("old") == report
    assert json.loads((owners / "old.json").read_text(encoding="utf-8"))["claimed_at"]
    (owners / "evil.json").write_text(json.dumps({"user_id": "../../etc"}), encoding="utf-8")
    with pytest.raises(NotFound):  # 主人格式不對：當作沒有，不拿它拼路徑
        get_report("evil")


def test_broken_session_file_and_index_rows_give_clean_errors(dirs):
    (dirs.runs / "sessions" / "arr.json").write_text("[1, 2]", encoding="utf-8")
    (dirs.runs / "sessions" / "noreps.json").write_text('{"session_id": "noreps"}', "utf-8")
    index = dirs.data / "users" / "demo_novice" / "index.json"
    index.parent.mkdir(parents=True)
    row = {"session_id": "ok1", "created_at": 1702300000, "exercise": "bicep_curl",
           "reps_counted": 1, "top_errors": [], "report_available": True}  # fmt: skip
    index.write_text(json.dumps([None, "x", row]), encoding="utf-8")
    arr, noreps, listed = _calls(
        build_main(),
        ("session_get_session", {"session_id": "arr"}),
        ("session_get_rep_table", {"session_id": "noreps"}),
        ("session_list", {"user_id": "demo_novice"}),
    )
    assert arr.is_error and "不是 JSON 物件" in _text(arr)
    assert noreps.is_error and "沒有 reps" in _text(noreps)
    assert not listed.is_error
    assert [r["session_id"] for r in _json(listed)["sessions"]] == ["ok1"]
