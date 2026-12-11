"""ROY-606 驗收：經主 MCP server 呼叫 judge_ask_rep（假模型），四種情況＋呼叫紀錄。

全部經 build_main() 掛載後的 judge_ask_rep 呼叫（fastmcp.Client），不直接呼叫 Python 函式。
假模型的回答用 GC_JUDGE_FAKE_SCRIPT 控制；逾時是假模型真的 sleep、judge 真的等不到，不 mock。
用 `pytest -s` 跑會印出正常情況的回傳 JSON 和呼叫紀錄那一列（PR 證據用）。
"""

from __future__ import annotations

import json
import math
import time

import anyio
from fastmcp import Client

from groundedcoach.config import REPO_ROOT
from groundedcoach.mcp import build_main

FIELDS = {
    "rep",
    "question_id",
    "kind",
    "choice",
    "probabilities",
    "confidence",
    "verdict",
    "judgeable",
    "reason",
    "used_frames",
    "latency_ms",
    "model",
}
VISIBILITY = ["body_in_frame", "arm_visible"]
FORM = ["upper_arm_swing", "trunk_swing", "control"]


def _by_id(results: list[dict]) -> dict[str, dict]:
    return {r["question_id"]: r for r in results}


def _last_log(judge_env) -> dict:
    lines = judge_env.log_lines()
    assert lines, "沒有呼叫紀錄"
    return json.loads(lines[-1])


# ---- 命名表正本 -----------------------------------------------------------------------


def test_tool_matches_the_naming_contract():
    """參數名、必填、型別、唯讀照 contracts/mcp/judge.json（C1g 正本）。"""
    contract = json.loads((REPO_ROOT / "contracts" / "mcp" / "judge.json").read_text("utf-8"))
    spec = next(t for t in contract["tools"] if t["local_name"] == "ask_rep")

    async def go():
        async with Client(build_main()) as c:
            return {t.name: t for t in await c.list_tools()}

    tools = anyio.run(go)
    assert spec["mounted_name"] in tools
    tool = tools[spec["mounted_name"]]
    props = tool.input_schema["properties"]
    assert list(props) == [p["name"] for p in spec["params"]]
    assert set(tool.input_schema.get("required", [])) == {
        p["name"] for p in spec["params"] if p["required"]
    }
    for p in spec["params"]:
        types = {s.get("type") for s in props[p["name"]].get("anyOf", [props[p["name"]]])}
        assert p["type"] in types, (p["name"], props[p["name"]])
        if p["type"] == "array":
            item = next(
                s for s in props[p["name"]].get("anyOf", [props[p["name"]]]) if "items" in s
            )
            assert item["items"]["type"] == p["items"]
    assert tool.annotations.read_only_hint is spec["read_only"] is True


# ---- 驗收 1：正常 ---------------------------------------------------------------------


def test_normal_every_question_has_all_fields(judge_env, ask):
    before = len(judge_env.log_lines())
    results = ask(judge_env.args(rep=2))
    print("judge_ask_rep =", json.dumps(results, ensure_ascii=False, indent=2))

    assert [r["question_id"] for r in results] == VISIBILITY + FORM
    for r in results:
        assert set(r) == FIELDS
        assert r["rep"] == 2 and r["judgeable"] is True and r["reason"] is None
        assert r["used_frames"] == ["rep2_bottom", "rep2_mid", "rep2_top"]
        assert r["latency_ms"] >= 0 and r["model"] == "fake/judge-v0"
        assert math.isclose(sum(r["probabilities"].values()), 1.0, abs_tol=1e-6)
        assert r["confidence"] == r["probabilities"][r["choice"]]
    got = _by_id(results)
    assert [got[q]["kind"] for q in VISIBILITY + FORM] == ["visibility"] * 2 + ["form"] * 3
    assert got["arm_visible"]["probabilities"] == {"true": 0.9, "false": 0.1}
    assert got["arm_visible"]["verdict"] == "true"
    assert set(got["upper_arm_swing"]["probabilities"]) == {
        "none",
        "slight",
        "large",
        "cannot_tell",
    }
    assert got["upper_arm_swing"]["choice"] == got["upper_arm_swing"]["verdict"] == "none"
    assert got["trunk_swing"]["probabilities"] == {"true": 0.1, "false": 0.9}  # 假模型預設沒毛病
    assert got["trunk_swing"]["verdict"] == "false"
    assert got["control"]["choice"] == "uncontrolled"  # 等級題：選項是 criteria 的等級

    # 呼叫紀錄多一行
    lines = judge_env.log_lines()
    assert len(lines) == before + 1
    print("judge_calls.jsonl +1 =", lines[-1])
    row = json.loads(lines[-1])
    assert row["outcome"] == "ok" and row["provider"] == "fake" and row["model"] == "fake/judge-v0"
    assert row["question_ids"] == VISIBILITY + FORM
    assert row["keyframe_ids"] == ["rep2_bottom", "rep2_mid", "rep2_top"]
    assert row["cost_usd"] == 0.0 and row["error_type"] is None


def test_question_ids_subset_still_checks_visibility(judge_env, ask):
    results = ask(judge_env.args(question_ids=["trunk_swing"]))
    assert [r["question_id"] for r in results] == VISIBILITY + ["trunk_swing"]


# ---- 驗收 2：可見性不足 ----------------------------------------------------------------


def test_not_visible_marks_the_whole_rep_unjudgeable(judge_env, ask):
    judge_env.script({"answers": {"arm_visible": {"true": 0.2, "false": 0.8}}})
    got = _by_id(ask(judge_env.args()))

    # 可見性題本身照實回機率
    assert got["arm_visible"]["judgeable"] is True
    assert got["arm_visible"]["probabilities"] == {"true": 0.2, "false": 0.8}
    assert got["arm_visible"]["verdict"] == "false"
    # 判斷題整下不可判，不回機率
    for q in FORM:
        r = got[q]
        assert r["judgeable"] is False and r["reason"] == "not_visible"
        assert r["choice"] is None and r["verdict"] is None and r["confidence"] is None
        assert r["probabilities"] == {}
        assert r["used_frames"] == ["rep2_bottom", "rep2_mid", "rep2_top"]
    assert _last_log(judge_env)["outcome"] == "not_visible"


def test_visibility_exactly_at_threshold_counts_as_visible(judge_env, ask):
    judge_env.script({"answers": {"body_in_frame": {"true": 0.5, "false": 0.5}}})
    got = _by_id(ask(judge_env.args()))
    assert all(got[q]["judgeable"] for q in FORM)
    assert got["body_in_frame"]["verdict"] == "cannot_tell"  # 0.5 看得到，但沒到 0.7


# ---- 驗收 3：機率落在中間 --------------------------------------------------------------


def test_middle_probability_is_cannot_tell_but_still_judgeable(judge_env, ask):
    judge_env.script(
        {
            "answers": {
                # 12/10 Gemini 對「上臂往前甩」的回答：沒有 0.65 → 落在中間
                "upper_arm_swing": {"none": 0.65, "slight": 0.2, "large": 0.1, "cannot_tell": 0.05},
                "trunk_swing": {"true": 0.45, "false": 0.55},
                "control": {"uncontrolled": 0.2, "partly controlled": 0.3, "fully controlled": 0.5},
            }
        }
    )
    got = _by_id(ask(judge_env.args()))
    for q, choice, conf in [
        ("upper_arm_swing", "none", 0.65),
        ("trunk_swing", "false", 0.55),
        ("control", "fully controlled", 0.5),
    ]:
        r = got[q]
        assert r["judgeable"] is True and r["reason"] is None
        assert r["verdict"] == "cannot_tell"
        assert r["choice"] == choice and r["confidence"] == conf
    assert _last_log(judge_env)["outcome"] == "ok"


def test_thresholds_are_inclusive_and_env_overridable(judge_env, ask):
    judge_env.script(
        {
            "answers": {
                "trunk_swing": {"true": 0.3, "false": 0.7},
                "upper_arm_swing": {"none": 0.7, "slight": 0.1, "large": 0.1, "cannot_tell": 0.1},
            }
        }
    )
    got = _by_id(ask(judge_env.args()))
    assert got["trunk_swing"]["verdict"] == "false"  # ≤0.3 算沒有
    assert got["upper_arm_swing"]["verdict"] == "none"  # ≥0.7 算確定

    judge_env.monkeypatch.setenv("GC_JUDGE_YES_MIN", "0.8")
    judge_env.monkeypatch.setenv("GC_JUDGE_NO_MAX", "0.2")
    got = _by_id(ask(judge_env.args()))
    assert got["trunk_swing"]["verdict"] == "cannot_tell"
    assert got["upper_arm_swing"]["verdict"] == "cannot_tell"


# ---- 驗收 4：模型逾時 -----------------------------------------------------------------


def test_model_timeout_marks_the_whole_rep_unjudgeable(judge_env, ask):
    judge_env.script({"delay_s": 5})  # 假模型真的 sleep 5 秒
    judge_env.monkeypatch.setenv("GC_JUDGE_TIMEOUT_S", "0.2")
    t0 = time.perf_counter()
    results = ask(judge_env.args())
    elapsed = time.perf_counter() - t0

    assert elapsed < 3, f"等了 {elapsed:.1f}s：沒有在逾時後放棄"
    assert [r["question_id"] for r in results] == VISIBILITY + FORM
    for r in results:
        assert r["judgeable"] is False and r["reason"] == "timeout"
        assert r["choice"] is None and r["verdict"] is None and r["probabilities"] == {}
        assert 150 <= r["latency_ms"] < 3000
        assert r["used_frames"] == ["rep2_bottom", "rep2_mid", "rep2_top"]
    row = _last_log(judge_env)
    assert row["outcome"] == "timeout" and row["error_type"] == "TimeoutError"


def test_model_error_marks_the_whole_rep_unjudgeable(judge_env, ask):
    judge_env.script({"error": "upstream 502 for key-in-message"})
    results = ask(judge_env.args())
    assert {(r["judgeable"], r["reason"]) for r in results} == {(False, "provider_error")}
    row = _last_log(judge_env)
    assert row["outcome"] == "provider_error" and row["error_type"] == "RuntimeError"
    assert "key-in-message" not in judge_env.log_lines()[-1]  # 例外訊息不進紀錄


# ---- 呼叫紀錄：不含影像、路徑、金鑰 ----------------------------------------------------


def test_call_log_has_no_image_path_or_key(judge_env, ask):
    fake_key = "sk-or-v1-" + "f" * 40  # 測試用的假值，不是真金鑰
    judge_env.monkeypatch.setenv("OPENROUTER_API_KEY", fake_key)
    ask(judge_env.args())
    line = judge_env.log_lines()[-1]
    assert fake_key not in line
    assert str(judge_env.root) not in line and ".jpg" not in line  # 只寫關鍵幀代號
    for needle in ("base64", "data:image", "/9j/", "iVBOR"):
        assert needle not in line


# ---- 輸入錯：回 MCP 錯誤，不寫紀錄 -----------------------------------------------------


def test_bad_inputs_are_tool_errors(judge_env, call_tool):
    cases = [
        ({"session_id": "nope"}, "session not found"),
        ({"session_id": "../etc"}, "session not found"),
        ({"keyframe_ids": ["rep2_bottom", "rep1_top"]}, "rep1_top 是第 1 下"),
        ({"keyframe_ids": ["rep9_top"]}, "keyframe not found"),
        ({"keyframe_ids": []}, "不能是空的"),
        ({"question_ids": ["no_such_q"]}, "unknown question_ids"),
        ({"exercise": "squat"}, "不是 squat"),
        ({"rep": 0}, "從 1 起"),
        ({"question_ids": []}, "question_ids 不能是空的"),
    ]
    for over, expect in cases:
        res = call_tool(judge_env.args(**over))
        assert res.is_error, over
        assert expect in res.content[0].text, (over, res.content[0].text)
    assert judge_env.log_lines() == []


def test_keyframe_ref_outside_runs_dir_is_rejected(judge_env, call_tool):
    path = judge_env.runs_dir / "sessions" / "demo-bicep-0001.json"
    session = json.loads(path.read_text("utf-8"))
    kf = next(k for k in session["keyframes"] if k["id"] == "rep2_bottom")
    kf["ref"] = "../outside.jpg"
    (judge_env.root / "outside.jpg").write_bytes(b"\xff\xd8\xff")
    path.write_text(json.dumps(session), "utf-8")
    res = call_tool(judge_env.args())
    assert res.is_error and "相對路徑" in res.content[0].text


# ---- 拍攝角度：不適用的題目不問 -------------------------------------------------------


def _set_rep_view(judge_env, rep: int, view: str) -> None:
    path = judge_env.runs_dir / "sessions" / "demo-bicep-0001.json"
    session = json.loads(path.read_text("utf-8"))
    next(r for r in session["reps"] if r["rep"] == rep)["view"] = view
    path.write_text(json.dumps(session), "utf-8")


def test_questions_for_other_views_are_not_asked(judge_env, ask):
    _set_rep_view(judge_env, 2, "front")  # 判斷題都只適用側面、3/4 側面
    got = _by_id(ask(judge_env.args()))
    assert all(got[q]["judgeable"] for q in VISIBILITY)
    for q in FORM:
        r = got[q]
        assert (r["judgeable"], r["reason"], r["used_frames"], r["model"]) == (
            False,
            "view_not_supported",
            [],
            None,
        )
    row = _last_log(judge_env)
    assert row["question_ids"] == VISIBILITY and row["outcome"] == "ok"


def test_unknown_view_asks_everything(judge_env, ask):
    _set_rep_view(judge_env, 2, "unknown")
    assert all(r["judgeable"] for r in ask(judge_env.args()))


def test_off_view_question_keeps_its_reason_when_the_model_fails(judge_env, ask):
    _set_rep_view(judge_env, 2, "front")
    judge_env.script({"error": "should not be called"})
    results = ask(judge_env.args(question_ids=["trunk_swing"]))
    # 可見性題適用正面，照問 → 假模型丟錯；判斷題不適用
    assert {r["question_id"]: r["reason"] for r in results} == {
        "body_in_frame": "provider_error",
        "arm_visible": "provider_error",
        "trunk_swing": "view_not_supported",
    }


def test_broken_session_or_fake_script_is_a_tool_error(judge_env, call_tool):
    path = judge_env.runs_dir / "sessions" / "demo-bicep-0001.json"
    good = path.read_text("utf-8")
    path.write_text("[]", "utf-8")
    res = call_tool(judge_env.args())
    assert res.is_error and "不是合法的 session JSON 物件" in res.content[0].text

    path.write_text(good, "utf-8")
    for script, expect in [([1, 2], "要是 JSON 物件"), ({"delay_s": "slow"}, "delay_s 要是數字")]:
        judge_env.script(script)
        res = call_tool(judge_env.args())
        assert res.is_error and expect in res.content[0].text, res.content[0].text
    assert judge_env.log_lines() == []
