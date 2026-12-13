"""ROY-781：verifier_check_rep（即時每一下）經主 MCP server：一下的數據列＋模型結果 → 報告 reps[] 的一項。

全部經 build_main() 掛載後的名字呼叫（fastmcp.Client）。session 檔刻意不存在。
模型結果是 judge 假模型回的格式（judge_result），和 C8、報告的檢查清單同一條規則。
"""

from __future__ import annotations

import json
import shutil

import anyio
import pytest
from fastmcp import Client

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.contracts import validate
from groundedcoach.mcp import build_main

TOOL = "verifier_check_rep"
JOB = "web-1b4e28ba-2fa1-41d2-883f-0016d3cca427"


@pytest.fixture(autouse=True)
def runs(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    for name in ("GC_XCHECK_HIGH", "GC_XCHECK_LOW"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "runs"


def rc(rule_id, status, feature, op, threshold, value, triggered_by=None, reason=None) -> dict:
    return {"rule_id": rule_id, "status": status, "reason": reason, "feature": feature, "op": op,
            "threshold": threshold, "value": value, "triggered_by": triggered_by}  # fmt: skip


ROW = {
    "rep": 3,
    "view": None,
    "rule_checks": [
        rc("upper_arm_swing", "ok", "upper_arm_range_deg", ">", 35, 10.6),
        rc("trunk_swing", "flagged", "trunk_swing_deg", ">", 10, 14.2, "primary"),
    ],
    "flags": ["trunk_swing"],
}


def judged(upper: dict, torso: dict, rep: int = 3, visible: float = 0.9) -> list[dict]:
    """judge_ask_live_rep 回的格式（只列 C8 讀得到的欄位）。"""
    frames = [f"rep{rep}_bottom", f"rep{rep}_mid", f"rep{rep}_top"]

    def r(qid, kind, probs):
        choice = max(probs, key=probs.get)
        return {"rep": rep, "question_id": qid, "kind": kind, "choice": choice,
                "probabilities": probs, "confidence": probs[choice], "verdict": choice,
                "judgeable": True, "reason": None, "used_frames": frames, "latency_ms": 281.0,
                "model": "typesafe/jev-1.14-20261014"}  # fmt: skip

    def blank(qid):  # judge service：可見性低於門檻時，判斷題整下不可判
        return {**r(qid, "form", {"x": 1.0}), "choice": None, "probabilities": {},
                "confidence": None, "verdict": None, "judgeable": False, "reason": "not_visible"}  # fmt: skip

    vis = r("arm_visible", "visibility", {"true": visible, "false": round(1 - visible, 2)})
    if visible < 0.5:
        return [vis, blank("upper_arm_swing"), blank("torso_swing")]
    return [vis, r("upper_arm_swing", "form", upper), r("torso_swing", "form", torso)]


NO_SWING = {"none": 0.85, "slight": 0.1, "large": 0.03, "cannot_tell": 0.02}
BIG_SWING = {"none": 0.05, "slight": 0.05, "large": 0.88, "cannot_tell": 0.02}


def call(a: dict):
    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool(TOOL, a, raise_on_error=False, meta={"job_id": JOB})

    return anyio.run(go)


def ok(a: dict) -> dict:
    res = call(a)
    assert not res.is_error, res.content[0].text
    return res.structured_content


def test_tool_matches_the_naming_contract():
    contract = json.loads((REPO_ROOT / "contracts" / "mcp" / "verifier.json").read_text("utf-8"))
    spec = next(t for t in contract["tools"] if t["local_name"] == "check_rep")

    async def go():
        async with Client(build_main()) as c:
            return {t.name: t for t in await c.list_tools()}

    tool = anyio.run(go)[spec["mounted_name"]]
    props = tool.input_schema["properties"]
    assert list(props) == [p["name"] for p in spec["params"]]
    assert set(tool.input_schema.get("required", [])) == {
        p["name"] for p in spec["params"] if p["required"]
    }
    for p in spec["params"]:
        types = {s.get("type") for s in props[p["name"]].get("anyOf", [props[p["name"]]])}
        assert p["type"] in types, (p["name"], props[p["name"]])
    assert tool.annotations.read_only_hint is spec["read_only"] is True


def test_rule_and_model_per_rule_with_c8(runs):
    out = ok(
        {"exercise": "bicep_curl", "rep_row": ROW, "judge_results": judged(NO_SWING, NO_SWING)}
    )
    print("verifier_check_rep =", json.dumps(out, ensure_ascii=False)[:500])
    assert validate("check_row[]", out["checks"]) == []
    # 軀幹那列判不了（undecidable）、沒有要改的列 ⇒ 這一下是灰的
    assert (out["rep"], out["status"], out["n_issues"]) == (3, "undecidable", 0)
    rows = {c["rule_id"]: c for c in out["checks"]}
    assert list(rows) == ["upper_arm_swing", "trunk_swing"]  # 只列 rule_checks 有的規則
    up, trunk = rows["upper_arm_swing"], rows["trunk_swing"]
    assert (up["rule"]["flagged"], up["model"]["verdict"], up["cross_check"]["status"]) == (
        False, "no", "agree",
    )  # fmt: skip
    assert up["outcome"] == "ok"
    # 規則說有、模型說沒有：不一致，C8 不能說 ⇒ undecidable
    assert (trunk["rule"]["flagged"], trunk["model"]["verdict"]) == (True, "no")
    assert trunk["cross_check"] == {"status": "disagree", "reason_code": "rule_model_disagree",
                                    "can_say": False}  # fmt: skip
    assert trunk["outcome"] == "undecidable"
    assert up["keyframes"] == ["rep3_bottom", "rep3_mid", "rep3_top"]
    assert up["model"]["model"] == "typesafe/jev-1.14-20261014"
    audit = [json.loads(x) for x in (runs / "mcp_audit.jsonl").read_text().splitlines()]
    assert [(a["name"], a["namespace"], a["ok"], a["job_id"]) for a in audit] == [
        (TOOL, "verifier", True, JOB)
    ]


def test_model_agrees_with_a_flag_so_the_rep_is_fix(runs):
    out = ok(
        {"exercise": "bicep_curl", "rep_row": ROW, "judge_results": judged(NO_SWING, BIG_SWING)}
    )
    trunk = next(c for c in out["checks"] if c["rule_id"] == "trunk_swing")
    assert (trunk["cross_check"]["status"], trunk["outcome"]) == ("agree", "fix")
    assert (out["status"], out["n_issues"]) == ("fix", 1)


def test_model_cannot_see(runs):
    out = ok({"exercise": "bicep_curl", "rep_row": ROW,
              "judge_results": judged(NO_SWING, NO_SWING, visible=0.2)})  # fmt: skip
    assert {c["cross_check"]["status"] for c in out["checks"]} == {"not_visible"}


@pytest.mark.parametrize("results", [None, []])
def test_without_model_results_it_is_rules_only(runs, results):
    a = {"exercise": "bicep_curl", "rep_row": ROW}
    if results is not None:
        a["judge_results"] = results
    out = ok(a)
    assert {c["cross_check"]["status"] for c in out["checks"]} == {"no_model_result"}
    assert all(c["model"] is None and c["keyframes"] == [] for c in out["checks"])
    assert [c["outcome"] for c in out["checks"]] == ["ok", "fix"]


def test_other_reps_results_are_ignored(runs):
    out = ok({"exercise": "bicep_curl", "rep_row": ROW,
              "judge_results": judged(BIG_SWING, BIG_SWING, rep=4)})  # fmt: skip
    assert {c["cross_check"]["status"] for c in out["checks"]} == {"no_model_result"}


def test_row_without_rule_checks_lists_every_rule_and_reads_flags(runs):
    row = {"rep": 2, "view": "34", "flags": ["eccentric_fast"], "upper_arm_range_deg": 12.0,
           "trunk_swing_deg": 3.0, "shoulder_shift_norm": 0.02, "eccentric_sec": 0.6}  # fmt: skip
    out = ok({"exercise": "bicep_curl", "rep_row": row})
    rows = {c["rule_id"]: c for c in out["checks"]}
    assert list(rows) == ["upper_arm_swing", "trunk_swing", "elbow_flare", "eccentric_fast"]
    assert rows["eccentric_fast"]["rule"]["flagged"] is True
    assert rows["elbow_flare"]["rule"]["flagged"] is None  # 3/4 側拍看不到手肘外開
    assert validate("check_row[]", out["checks"]) == []


def test_pose_backend_swaps_thresholds(runs, tmp_path, monkeypatch):
    """門檻照姿勢後端換（calibration.json 的 by_backend）：改一份暫存動作資料夾的 mediapipe 門檻。"""
    ex = tmp_path / "exercises"
    shutil.copytree(EXERCISES_DIR / "bicep_curl", ex / "bicep_curl")
    path = ex / "bicep_curl" / "calibration.json"
    cal = json.loads(path.read_text("utf-8"))
    trunk = next(r for r in cal["rules"] if r["rule_id"] == "trunk_swing")
    trunk["by_backend"]["mediapipe"]["value"] = 5
    path.write_text(json.dumps(cal), "utf-8")
    monkeypatch.setenv("GC_EXERCISES_DIR", str(ex))
    row = {"rep": 1, "view": "34", "flags": [], "trunk_swing_deg": 3.0}
    thresholds = {}
    for pose in (None, "mediapipe_full"):
        out = ok({"exercise": "bicep_curl", "rep_row": row, "pose_backend": pose})
        thresholds[pose] = next(c for c in out["checks"] if c["rule_id"] == "trunk_swing")
    assert thresholds[None]["rule"]["threshold"] == 10
    assert thresholds["mediapipe_full"]["rule"]["threshold"] == 5


BAD = {
    "exercise": ({"exercise": "nope"}, "unknown exercise: 'nope'"),
    "traversal": ({"exercise": "../bicep_curl"}, "unknown exercise"),
    "too_big": ({"rep_row": {**ROW, "pad": "x" * 9000}}, "the limit is 8192"),
    "rep": ({"rep_row": {**ROW, "rep": 0}}, "rep_row.rep must be an integer from 1"),
    "unknown_rule": (
        {"rep_row": {**ROW, "rule_checks": [rc("knee_cave", "ok", "k", ">", 1, 0)]}},
        "unknown rule_id",
    ),  # fmt: skip
    "repeated_rule": (
        {"rep_row": {**ROW, "rule_checks": ROW["rule_checks"][:1] * 2}},
        "duplicate rule_id",
    ),  # fmt: skip
    "empty_rules": ({"rep_row": {**ROW, "rule_checks": []}}, "non-empty list"),
    "image": ({"rep_row": {**ROW, "note": "data:image/jpeg;base64,AAAA"}}, "rep_row"),
}


@pytest.mark.parametrize("case", list(BAD))
def test_bad_input_is_a_tool_error(runs, case):
    over, needle = BAD[case]
    res = call({"exercise": "bicep_curl", "rep_row": ROW, **over})
    assert res.is_error and needle in res.content[0].text, res.content[0].text
    assert str(EXERCISES_DIR) not in res.content[0].text  # 錯誤訊息不帶伺服器上的路徑
