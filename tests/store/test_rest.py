"""ROY-647 D5a3 步驟 2：組間休息建議（session_rest_advice、GET /api/sessions/{id}/rest）。

驗收對照：7 經 MCP 回 RestAdvice、8 單調性與倍率、9 上下限（掃格點）、10 壞輸入不丟例外、
11 的端點部分（和 MCP 同格式）。站與報告在 tests/agents/test_rest_station.py。
"""

from __future__ import annotations

import asyncio
import itertools
import json
import math
import os
import re
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from starlette.applications import Starlette
from starlette.testclient import TestClient

from groundedcoach.api.routes import rest as rest_routes
from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.mcp.main import build_main
from groundedcoach.mcp.settings import McpSettings
from groundedcoach.store import policy, rest

PERSONA = Path(__file__).resolve().parents[1] / "fixtures" / "persona"
DEMO_USERS = ("demo_novice", "demo_injured", "demo_advanced")
URL_RE = re.compile(r"^https?://[^\s/]+\.\S+$")

EXERCISES = (*rest.load_table()["exercises"], "unknown_move")
VL_SWEEP = [x / 2 for x in range(20, 61)]  # 10%–30%，每 0.5%
LEVEL_MULT = {lv: policy.level_values(lv)["rest_multiplier"] for lv in policy.LEVELS}


def session_doc(exercise: str, user_id: str | None, vl: Any = None) -> dict:
    """測試只用到 session 的這幾個鍵（動作、使用者、D13 的速度衰退）。"""
    metrics = {} if vl is None else {"velocity_loss_pct": vl}
    return {"session_id": "x", "exercise": exercise, "user_id": user_id, "set_metrics": metrics}


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    data, runs = tmp_path / "data", tmp_path / "runs"
    monkeypatch.setenv("GC_DATA_DIR", str(data))
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.setenv("GC_MCP_STUBS", "off")
    for user_id in DEMO_USERS:
        profile = json.loads((PERSONA / "user_profile" / f"{user_id}.json").read_text("utf-8"))
        path = data / "users" / user_id / "profile.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
    sessions = {
        "s-novice-curl": session_doc("bicep_curl", "demo_novice"),
        "s-advanced-curl": session_doc("bicep_curl", "demo_advanced", 32.0),
        "s-tired-curl": session_doc("bicep_curl", "demo_novice", 22.5),
        "s-bad-vl": session_doc("bicep_curl", "demo_novice", 250),
        "s-no-user": session_doc("deadlift", None),
    }
    (runs / "sessions").mkdir(parents=True)
    for sid, doc in sessions.items():
        (runs / "sessions" / f"{sid}.json").write_text(json.dumps({**doc, "session_id": sid}))
    return {"data": data, "runs": runs}


def assert_rest_advice(out: dict) -> None:
    """合約 C1c 的 RestAdvice 形狀（ROY-650 合併前的替代檢查；合併後另有 schema 檢查）。"""
    assert tuple(out) == rest.REST_ADVICE_FIELDS
    assert tuple(out["basis"]) == rest.BASIS_FIELDS
    assert isinstance(out["seconds"], int) and 30 <= out["seconds"] <= 300
    basis = out["basis"]
    assert basis["level"] in policy.LEVELS
    assert basis["value_status"] in policy.VALUE_STATUSES
    # 依據：source 是出處網址，或 value_status 明寫 proposed
    assert (basis["source"] is not None and URL_RE.match(basis["source"])) or (
        basis["value_status"] == "proposed"
    )
    if basis["value_status"] == "source":
        assert basis["source"] is not None
    assert set(out["reason"]) == {"en", "zh"} and all(out["reason"].values())


# ── 表：每條都有依據 ────────────────────────────────────────────────────────────────


def test_every_table_entry_has_a_basis() -> None:
    table = rest.load_table()
    urls = {s["url"] for s in table["sources"]}
    assert all(s["quote"] for s in table["sources"])  # 出處都附原文
    entries = [table["bounds_sec"], table["velocity_loss"], table["generic"]]
    entries += list(table["exercises"].values())
    for entry in entries:
        assert entry["value_status"] in policy.VALUE_STATUSES
        assert entry["source"] is None or entry["source"] in urls
        assert entry["value_status"] != "source" or entry["source"]
    for entry in [table["generic"], *table["exercises"].values()]:
        lo, hi = entry["range_sec"]
        assert lo <= entry["base_sec"] <= hi  # 選的點在出處的範圍裡


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda t: t["exercises"]["bicep_curl"].pop("value_status"), "缺 value_status"),
        (lambda t: t["generic"].update(value_status=None), "每條都要有依據"),
        (lambda t: t["generic"].update(value_status="source", source=None), "要有出處網址"),
        (
            lambda t: t["exercises"]["squat"].update(source="https://example.com/x"),
            "沒有列在 sources",
        ),
        (lambda t: t["exercises"]["squat"].update(base_sec=200), "不在出處的範圍"),
        (lambda t: t["sources"][0].update(quote=[]), "要附原文"),
        (lambda t: t["velocity_loss"]["steps"].reverse(), "min_pct 要遞增"),
        (lambda t: t["velocity_loss"]["steps"][2].update(add_sec=0), "add_sec 不能變少"),
        (lambda t: t["exercises"]["bicep_curl"].update(note="x"), "不認得的鍵"),
    ],
    ids=[
        "no-status",
        "null-status",
        "source-without-url",
        "url-not-in-sources",
        "base-out-of-range",
        "source-without-quote",
        "steps-not-increasing",
        "add-decreasing",
        "unknown-key",
    ],  # fmt: skip
)
def test_bad_table_is_rejected_at_load(tmp_path: Path, edit, match: str) -> None:
    raw = json.loads(rest.TABLE_PATH.read_text(encoding="utf-8"))
    edit(raw)
    path = tmp_path / "rest_table.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(rest.RestTableError, match=match):
        rest.load_table(path)


# ── 驗收 7：經 MCP 呼叫 session_rest_advice ─────────────────────────────────────────

STAND_IN = """\
# ROY-675 的 session、profile server 合併前的替身：和它們一樣在建 server 時呼叫加掛點 register(server)
from fastmcp import FastMCP

from groundedcoach.store.{module} import register

NAMESPACE = "{namespace}"
server = FastMCP(NAMESPACE)
register(server)
"""


def build_stand_in_main(tmp_path: Path):
    servers = tmp_path / "servers"
    servers.mkdir(exist_ok=True)
    for namespace, module in (("profile", "policy"), ("session", "rest")):
        (servers / f"{namespace}.py").write_text(
            STAND_IN.format(module=module, namespace=namespace), encoding="utf-8"
        )
    return build_main(servers_dir=servers, settings=McpSettings(servers_dir=servers))


def call_tools(main, calls: list[tuple[str, dict]]) -> tuple[dict, list[Any]]:
    async def run():
        async with Client(main) as client:
            tools = {t.name: t for t in await client.list_tools()}
            results = [await client.call_tool(n, a, raise_on_error=False) for n, a in calls]
            return tools, results

    return asyncio.run(run())


def test_session_rest_advice_over_mcp(store, tmp_path: Path) -> None:
    tools, (res, bad_user, missing, bad_id) = call_tools(
        build_stand_in_main(tmp_path),
        [
            ("session_rest_advice", {"session_id": "s-novice-curl", "user_id": "demo_novice"}),
            ("session_rest_advice", {"session_id": "s-novice-curl", "user_id": "Demo/x"}),
            ("session_rest_advice", {"session_id": "nope", "user_id": "demo_novice"}),
            ("session_rest_advice", {"session_id": "../x", "user_id": "demo_novice"}),
        ],
    )
    assert tools["session_rest_advice"].annotations.read_only_hint is True
    params = tools["session_rest_advice"].input_schema["properties"]
    assert set(params) == {"session_id", "user_id"}  # 照命名表 contracts/mcp/session.json
    out = res.structured_content
    assert not res.is_error
    assert_rest_advice(out)
    assert out["session_id"] == "s-novice-curl"
    # bicep_curl、新手、沒有速度衰退：75 秒 × 新手倍率 1.2 = 90 秒
    assert out["seconds"] == 90
    assert out["basis"] == {
        "level": "beginner",
        "velocity_loss_pct": None,
        "value_status": "proposed",
        "source": "https://doi.org/10.1249/MSS.0b013e3181915670",
    }
    assert bad_user.is_error and missing.is_error and bad_id.is_error


def test_novice_and_advanced_get_different_rest_for_the_same_session(store, tmp_path) -> None:
    calls = [
        ("session_rest_advice", {"session_id": "s-advanced-curl", "user_id": u})
        for u in ("demo_novice", "demo_advanced")
    ]
    _, (novice, advanced) = call_tools(build_stand_in_main(tmp_path), calls)
    assert novice.structured_content["seconds"] > advanced.structured_content["seconds"]
    assert novice.structured_content["basis"]["level"] == "beginner"
    assert advanced.structured_content["basis"]["level"] == "advanced"


# ── 驗收 8：單調性、程度、倍率 ──────────────────────────────────────────────────────


def seconds(exercise: str, level: str, vl: Any = None, mult: Any = 1.0) -> int:
    return rest.compute_rest_advice(exercise, level, vl, mult)["seconds"]


@pytest.mark.parametrize("exercise", EXERCISES)
@pytest.mark.parametrize("level", policy.LEVELS)
def test_more_velocity_loss_never_means_less_rest(exercise: str, level: str) -> None:
    for mult in (1.0, LEVEL_MULT[level]):
        series = [seconds(exercise, level, vl, mult) for vl in VL_SWEEP]
        assert series == sorted(series), series
        assert seconds(exercise, level, 30, mult) > seconds(exercise, level, 10, mult)


@pytest.mark.parametrize("exercise", EXERCISES)
def test_novice_rests_at_least_as_long_as_advanced(exercise: str) -> None:
    for vl in (None, *VL_SWEEP, 45, 80):
        # 同樣的倍率：程度不另外加減
        assert seconds(exercise, "beginner", vl) >= seconds(exercise, "advanced", vl)
        # 各自的 policy 倍率（新手 1.2、老手 0.9）：新手一定比較久
        novice = seconds(exercise, "beginner", vl, LEVEL_MULT["beginner"])
        intermediate = seconds(exercise, "intermediate", vl, LEVEL_MULT["intermediate"])
        advanced = seconds(exercise, "advanced", vl, LEVEL_MULT["advanced"])
        assert novice > advanced
        assert novice >= intermediate >= advanced


@pytest.mark.parametrize("exercise", EXERCISES)
@pytest.mark.parametrize("vl", [None, 0, 15, 22.5, 30, 41])
def test_multiplier_scales_and_rounds_to_5_seconds(exercise: str, vl: Any) -> None:
    plain = seconds(exercise, "intermediate", vl, 1.0)
    assert seconds(exercise, "intermediate", vl, 1.2) == rest.round_to(plain * 1.2, 5)
    assert seconds(exercise, "intermediate", vl, 1.2) % 5 == 0


def test_round_to_is_half_up() -> None:
    assert [rest.round_to(x, 5) for x in (62.5, 67.5, 72.4, 72.5, 90.0)] == [65, 70, 70, 75, 90]


# ── 驗收 9：上下限（掃格點） ────────────────────────────────────────────────────────

GRID_LEVELS = (*policy.LEVELS, "god", None)
GRID_VL = (None, -10, -0.1, 0, 5, 10, 19.9, 20, 29.9, 30, 40, 75, 100, 100.1, 250, math.nan,
           math.inf, "30", True, 1e308, 10**400, -(10**400))  # fmt: skip
GRID_MULT = (0.1, 0.5, 0.9, 1.0, 1.2, 2.0, 5.0, 100.0, 0, -1, math.nan, None, "1.2", 1e308,
             10**400, -1e308)  # fmt: skip


def test_seconds_stay_within_30_to_300_for_every_input() -> None:
    n = 0
    for ex, lv, vl, m in itertools.product(EXERCISES, GRID_LEVELS, GRID_VL, GRID_MULT):
        out = rest.compute_rest_advice(ex, lv, vl, m)
        assert isinstance(out["seconds"], int) and 30 <= out["seconds"] <= 300, (ex, lv, vl, m)
        assert out["seconds"] % 5 == 0
        n += 1
    assert n == len(EXERCISES) * len(GRID_LEVELS) * len(GRID_VL) * len(GRID_MULT)


def test_clamping_is_explained() -> None:
    low = rest.compute_rest_advice("bicep_curl", "advanced", None, 0.1)
    high = rest.compute_rest_advice("bicep_curl", "beginner", 80, 5.0)
    assert (low["seconds"], high["seconds"]) == (30, 300)
    assert "30–300" in low["reason"]["en"] and "30–300" in high["reason"]["zh"]


# ── 驗收 10：壞輸入當成沒有疲勞資料、未知動作用通用表 ────────────────────────────────


@pytest.mark.parametrize("vl", [-10, 250, math.nan, "30", True])
def test_out_of_range_velocity_loss_is_treated_as_no_data(vl: Any) -> None:
    out = rest.compute_rest_advice("bicep_curl", "beginner", vl, 1.2)
    clean = rest.compute_rest_advice("bicep_curl", "beginner", None, 1.2)
    assert out["seconds"] == clean["seconds"]
    assert out["basis"]["velocity_loss_pct"] is None
    assert "treated as no fatigue data" in out["reason"]["en"]
    assert "當成沒有疲勞資料" in out["reason"]["zh"]


def test_bad_velocity_loss_from_the_session_does_not_raise(store) -> None:
    out = rest.rest_advice_for_session("s-bad-vl")
    assert_rest_advice(out)
    assert "250%" in out["reason"]["en"] and out["basis"]["velocity_loss_pct"] is None


def test_unknown_exercise_uses_the_generic_table_and_says_fallback() -> None:
    out = rest.compute_rest_advice("deadlift", "intermediate")
    assert out["seconds"] == rest.load_table()["generic"]["base_sec"]
    assert "fallback" in out["reason"]["en"] and "fallback" in out["reason"]["zh"]
    known = rest.compute_rest_advice("bicep_curl", "intermediate")
    assert "fallback" not in known["reason"]["en"]


def test_velocity_loss_is_read_from_set_metrics(store) -> None:
    tired = rest.rest_advice_for_session("s-tired-curl", "demo_novice")
    assert tired["basis"]["velocity_loss_pct"] == 22.5
    # (75 + 15) × 1.2 = 108 → 110
    assert tired["seconds"] == 110
    assert "22.5%" in tired["reason"]["en"] and "多休息 15 秒" in tired["reason"]["zh"]


def test_session_without_user_uses_the_default_profile(store) -> None:
    out = rest.rest_advice_for_session("s-no-user")
    assert out["basis"]["level"] == "beginner"
    assert out["seconds"] == rest.round_to(90 * LEVEL_MULT["beginner"], 5)


def test_missing_session_and_bad_ids(store) -> None:
    with pytest.raises(rest.SessionNotFound):
        rest.rest_advice_for_session("nope")
    for sid, uid in (("../x", None), ("s-novice-curl", "Demo")):
        with pytest.raises(GCError, match="invalid"):
            rest.rest_advice_for_session(sid, uid)


# ── 驗收 11 的端點部分：GET /api/sessions/{session_id}/rest ────────────────────────────


def test_rest_endpoint_returns_the_same_advice_as_mcp(store, tmp_path: Path) -> None:
    client = TestClient(Starlette(routes=rest_routes.routes))
    r = client.get("/api/sessions/s-advanced-curl/rest")
    assert r.status_code == 200
    assert_rest_advice(r.json())
    _, (mcp_res,) = call_tools(
        build_stand_in_main(tmp_path),
        [("session_rest_advice", {"session_id": "s-advanced-curl", "user_id": "demo_advanced"})],
    )
    assert r.json() == mcp_res.structured_content

    missing = client.get("/api/sessions/nope/rest")
    assert missing.status_code == 404
    assert missing.json() == {"error": {"code": "not_found", "message": "session not found"}}
    bad = client.get("/api/sessions/bad.id/rest")
    assert bad.status_code == 400
    # 合約 errors.ts：message 一行英文、不回顯輸入
    assert bad.json() == {"error": {"code": "bad_request", "message": "invalid session_id"}}


def test_rest_endpoint_reports_a_broken_table_as_a_server_error(
    store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = json.loads(rest.TABLE_PATH.read_text(encoding="utf-8"))
    raw["generic"].pop("value_status")
    broken = tmp_path / "broken_rest_table.json"
    broken.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(rest, "TABLE_PATH", broken)
    r = TestClient(Starlette(routes=rest_routes.routes)).get("/api/sessions/s-novice-curl/rest")
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal"


# ── 審查第 1 輪 S1、S2：極端數值不丟例外；請求的錯和存的資料壞掉分開 ─────────────────


@pytest.mark.parametrize(
    ("vl", "mult"),
    [(None, 1e308), (10**400, 1.0), (-(10**400), 1.2), (1e308, 1e308), (None, 10**400)],
    ids=["huge-mult", "huge-int-vl", "huge-negative-vl", "both-huge", "huge-int-mult"],
)
def test_extreme_numbers_do_not_raise(vl: Any, mult: Any) -> None:
    out = rest.compute_rest_advice("bicep_curl", "beginner", vl, mult)
    assert 30 <= out["seconds"] <= 300 and out["seconds"] % 5 == 0
    assert out["basis"]["velocity_loss_pct"] is None
    json.dumps(out, allow_nan=False)  # 輸出是合法 JSON（沒有 inf、nan）


def write_session_text(store: dict[str, Path], sid: str, text: str) -> None:
    (store["runs"] / "sessions" / f"{sid}.json").write_text(text, encoding="utf-8")


def test_huge_velocity_loss_in_the_session_file_is_no_data(store) -> None:
    doc = session_doc("bicep_curl", "demo_novice")
    text = json.dumps(doc).replace(
        '"set_metrics": {}', '"set_metrics": {"velocity_loss_pct": ' + "9" * 400 + "}"
    )
    write_session_text(store, "s-huge", text)
    r = TestClient(Starlette(routes=rest_routes.routes)).get("/api/sessions/s-huge/rest")
    assert r.status_code == 200
    assert r.json()["basis"]["velocity_loss_pct"] is None
    assert "treated as no fatigue data" in r.json()["reason"]["en"]


@pytest.mark.parametrize(
    ("sid", "text"),
    [
        ("s-corrupt", "{not json"),
        ("s-list", "[1, 2]"),
        ("s-noex", json.dumps({"session_id": "s-noex", "user_id": "demo_novice"})),
        ("s-badex", json.dumps({"session_id": "s-badex", "exercise": "../x"})),
    ],
    ids=["corrupt-json", "not-an-object", "no-exercise", "bad-exercise"],
)
def test_broken_stored_session_is_a_server_error(store, sid: str, text: str) -> None:
    write_session_text(store, sid, text)
    r = TestClient(Starlette(routes=rest_routes.routes)).get(f"/api/sessions/{sid}/rest")
    assert r.status_code == 500
    assert r.json() == {"error": {"code": "internal", "message": "stored session is invalid"}}
    with pytest.raises(rest.StoredDataError):
        rest.rest_advice_for_session(sid)


def test_bad_session_id_is_a_request_error(store) -> None:
    with pytest.raises(rest.InvalidRequest):
        rest.rest_advice_for_session("../x")


# ── 合約（ROY-650）合併後才跑的 schema 比對 ──────────────────────────────────────────


def test_outputs_validate_against_the_contract_schema(store) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    cdir = Path(os.environ.get("GC_CONTRACTS_DIR") or REPO_ROOT / "contracts")
    path = cdir / "schema" / "rest_advice.schema.json"
    if not path.is_file():
        pytest.skip("合約 C1c（ROY-650）還沒合併：沒有 contracts/schema/rest_advice.schema.json")
    validator = jsonschema.Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))
    outs = [rest.rest_advice_for_session(s) for s in ("s-novice-curl", "s-bad-vl", "s-no-user")]
    outs += [
        {"session_id": "grid", **rest.compute_rest_advice(ex, lv, vl, m)}
        for ex, lv, vl, m in itertools.product(EXERCISES, GRID_LEVELS, GRID_VL[:12], GRID_MULT[:7])
    ]
    for out in outs:
        errors = [e.message for e in validator.iter_errors(out)]
        assert errors == [], (out, errors)
