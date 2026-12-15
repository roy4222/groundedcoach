"""D6b5 逐下檢查清單（ROY-690）：報告的 reps[]，每一下 × 每條規則一列。

驗收對照：
  1 筆數對得上       test_one_row_per_rule_for_every_counted_rep
  2 先紅後綠（12/10） test_rule_flagged_but_model_says_no_is_undecidable_not_fix
  3 看不到的不亂判   test_unobservable_rule_is_undecidable_and_keeps_the_d2d_reason
  5 句子連得到列     test_every_sentence_check_id_points_at_a_row
  4 走一次流程不在這裡（要真的總管與 API），見票上的證據。

規則和模型對不對得上，一律交給 D6b4 的裁定表（verifier/arbitration.py）；這裡不另寫裁定。
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from groundedcoach import contracts
from groundedcoach.agents import JobContext, StationError
from groundedcoach.agents.claims import build_candidates
from groundedcoach.agents.orchestrator import load_stations
from groundedcoach.agents.verifier_agent import verify_report
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.standards.loader import load_standards
from groundedcoach.verifier import arbitration
from groundedcoach.verifier.rep_checks import _unit, build_rep_checks, normalize_rules, rep_status
from groundedcoach.verifier.rules_verifier import verify_claim
from groundedcoach.verifier.settings import load_xcheck_settings
from tests.agents import coach_data

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = REPO / "contracts"
SESSION_EXAMPLE = CONTRACTS / "fixtures" / "session" / "bicep_curl.json"
JUDGE_EXAMPLES = CONTRACTS / "fixtures" / "judge_result"
REPORT_EXAMPLES = sorted((CONTRACTS / "fixtures" / "report").glob("*.json"))
CHECK_ID = re.compile(r"^r[1-9]\d*:[a-z0-9_]+$")  # 合約 report.ts 的 CheckId

# D4 題目檔（questions.json）的樣子：每題對到一條規則
QUESTIONS = {
    "exercise": "bicep_curl",
    "questions": [
        {
            "id": "q_upper_arm_swing",
            "type": "noul",
            "instructions": "Does the upper arm move forward or back during the curl?",
            "maps_to_rule": "upper_arm_swing",
        },
        {
            "id": "q_trunk_swing",
            "type": "noul",
            "instructions": "Is the torso swinging to help lift the weight?",
            "maps_to_rule": "trunk_swing",
        },
        {
            "id": "q_elbow_flare",
            "type": "noul",
            "instructions": "Do the elbows drift away from the body?",
            "maps_to_rule": "elbow_flare",
        },
    ],
}


@pytest.fixture(scope="module")
def rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _judge(rep: int, qid: str, p_true: float, **changes) -> dict:
    """合約的 judge_result 範例（noul_ok.json）換成這一下、這一題、這個「是」的機率。"""
    r = _read(JUDGE_EXAMPLES / "noul_ok.json")
    r.update(
        rep=rep,
        question_id=qid,
        choice="true" if p_true > 0.5 else "false",
        probabilities={"true": p_true, "false": round(1 - p_true, 2)},
        verdict="yes" if p_true >= 0.7 else "no" if p_true <= 0.3 else "uncertain",
        used_frames=[f"rep{rep}_{role}" for role in ("bottom", "mid", "top")],
    )
    r.update(changes)
    return r


def _rule_check(session: dict, rep: int, rule_id: str) -> dict:
    row = next(r for r in session["reps"] if r["rep"] == rep)
    return next(c for c in row["rule_checks"] if c["rule_id"] == rule_id)


def _three_reps() -> dict:
    """固定的合成 session（3 下）：合約範例的前 3 下，再改成要測的樣子。

    第 1 下：規則都沒旗標、模型都說沒有 → ok（手肘外開側拍看不到，不讓整下變灰）。
    第 2 下：12/10 的真實案例：規則標身體晃動，模型說沒晃 → 對不上。
    第 3 下：上臂晃動規則有旗標、模型也說有 → 要改。
    """
    s = _read(SESSION_EXAMPLE)
    s["reps"] = [r for r in s["reps"] if r["rep"] <= 3]
    s["keyframes"] = [k for k in s["keyframes"] if k["rep"] <= 3]
    s["summary"].update(reps_counted=3, reps_rejected=0)
    rep2 = s["reps"][1]
    rep2.update(flags=["trunk_swing"], trunk_swing_deg=12.2)
    _rule_check(s, 2, "trunk_swing").update(status="flagged", value=12.2, triggered_by="primary")
    rep3 = s["reps"][2]
    rep3["flags"] = ["upper_arm_swing"]
    _rule_check(s, 3, "upper_arm_swing").update(
        status="flagged", value=38.5, triggered_by="primary"
    )
    return s


def _three_rep_judges() -> dict[int, list[dict]]:
    """40 站存的樣子（D1f）：以第幾下為鍵，每下是 judge_ask_rep 回的清單。"""
    elbow = _read(JUDGE_EXAMPLES / "not_visible.json")
    elbow.update(rep=1, question_id="q_elbow_flare", used_frames=["rep1_mid"])
    return {
        1: [_judge(1, "q_upper_arm_swing", 0.12), _judge(1, "q_trunk_swing", 0.08), elbow],
        2: [_judge(2, "q_upper_arm_swing", 0.12), _judge(2, "q_trunk_swing", 0.08)],
        3: [_judge(3, "q_upper_arm_swing", 0.86), _judge(3, "q_trunk_swing", 0.1)],
    }


def _build(session=None, rules=None, judges=None, questions=QUESTIONS):
    return build_rep_checks(
        _three_reps() if session is None else session,
        load_exercise("bicep_curl", EXERCISES_DIR) if rules is None else rules,
        _three_rep_judges() if judges is None else judges,
        questions=questions,
    )


def _row(reps: list[dict], check_id: str) -> dict:
    return next(c for r in reps for c in r["checks"] if c["check_id"] == check_id)


# ---- 驗收 1：筆數對得上 ----------------------------------------------------------------


def test_one_row_per_rule_for_every_counted_rep(rules):
    reps = _build()
    rule_ids = [fc["id"] for fc in rules.form_checks]
    assert [r["rep"] for r in reps] == [1, 2, 3]
    for r in reps:
        assert [c["rule_id"] for c in r["checks"]] == rule_ids  # 照規則檔的順序
        assert [c["check_id"] for c in r["checks"]] == [f"r{r['rep']}:{x}" for x in rule_ids]
        assert all(CHECK_ID.match(c["check_id"]) and c["rep"] == r["rep"] for c in r["checks"])
        assert r["status"] in ("ok", "fix", "undecidable")
        assert r["n_issues"] == sum(c["outcome"] == "fix" for c in r["checks"])
    assert [(r["status"], r["n_issues"]) for r in reps] == [
        ("ok", 0),
        ("undecidable", 0),
        ("fix", 1),
    ]


def test_rejected_reps_get_no_row(rules):
    session = _read(SESSION_EXAMPLE)  # 7 下，第 7 下 outside_set 不計入
    reps = build_rep_checks(session, rules, [], questions=QUESTIONS)
    assert [r["rep"] for r in reps] == [1, 2, 3, 4, 5, 6]
    assert len(reps) == session["summary"]["reps_counted"]


# ---- 驗收 2：先紅後綠（12/10 的真實案例）---------------------------------------------


def test_rule_flagged_but_model_says_no_is_undecidable_not_fix():
    row = _row(_build(), "r2:trunk_swing")
    assert (row["rule"]["flagged"], row["rule"]["value"]) == (True, 12.2)
    assert row["rule"]["triggered_by"] == "primary"  # 照抄 D2d 的 rule_checks
    assert row["outcome"] == "undecidable"  # 不是 fix：只有規則一方說有，不能講
    assert row["cross_check"] == {
        "status": "disagree",
        "reason_code": "rule_model_disagree",
        "can_say": False,
    }
    assert (row["model"]["probability"], row["model"]["verdict"]) == (0.08, "no")


def test_the_1210_session_itself_without_rule_checks(rules):
    """12/10 的手寫最小資料（期中格式，沒有 rule_checks）：每下 flags 都有身體晃動，模型看第 2 下說沒晃。"""
    session = _read(REPO / "tests" / "fixtures" / "verifier" / "real_1210" / "session.json")
    judges = {2: [_judge(2, "q_trunk_swing", 0.08)]}
    reps = build_rep_checks(session, rules, judges, questions=QUESTIONS)
    row = _row(reps, "r2:trunk_swing")
    assert (row["rule"]["flagged"], row["rule"]["value"]) == (True, 6.8)  # 照 flags 與那一下的欄位
    # 6.8 度沒過主條件 10 度：旗標是「或」條件（肩膀位移）觸發的；第 1 下有值（0.12 > 0.10），
    # 第 2 下沒記值，但只剩這個條件能觸發
    assert _row(reps, "r1:trunk_swing")["rule"]["triggered_by"] == "or:shoulder_shift_norm"
    assert row["rule"]["triggered_by"] == "or:shoulder_shift_norm"
    assert (row["cross_check"]["status"], row["outcome"]) == ("disagree", "undecidable")
    others = [_row(reps, f"r{r}:trunk_swing") for r in (1, 3, 4, 5, 6)]
    assert {(c["cross_check"]["status"], c["outcome"]) for c in others} == {
        ("no_model_result", "fix")
    }


# ---- 驗收 3：看不到的不亂判 -------------------------------------------------------------


@pytest.mark.parametrize("reason", ["view_not_supported", "joint_out_of_frame", "low_confidence"])
def test_unobservable_rule_is_undecidable_and_keeps_the_d2d_reason(reason):
    session = _three_reps()
    _rule_check(session, 3, "trunk_swing").update(status="unobservable", reason=reason, value=None)
    reps = _build(session=session)
    for rep in (1, 2, 3):
        row = _row(reps, f"r{rep}:elbow_flare")  # 合約範例：側拍看不到手肘外開
        assert row["outcome"] == "undecidable"
        assert row["rule"]["flagged"] is None
        assert row["rule"]["null_reason"] == "view_not_supported"
    row = _row(reps, "r3:trunk_swing")  # 模型說沒晃，規則量不到：照樣不講
    assert row["model"]["verdict"] == "no"
    assert row["outcome"] == "undecidable"
    assert (row["rule"]["flagged"], row["rule"]["value"]) == (None, None)
    assert row["rule"]["null_reason"] == reason


# ---- 驗收 5：句子連得到列 ---------------------------------------------------------------


@pytest.mark.parametrize("example", REPORT_EXAMPLES, ids=lambda p: p.stem)
def test_every_sentence_check_id_points_at_a_row(example, rules):
    report = _read(example)
    reps = build_rep_checks(_read(SESSION_EXAMPLE), rules, [], questions=QUESTIONS)
    ids = {c["check_id"] for r in reps for c in r["checks"]}
    cited = [
        i for key in ("claims", "removed", "omitted") for s in report[key] for i in s["check_ids"]
    ]
    assert cited, "範例報告至少要有一句引用檢查列"
    assert [i for i in cited if i not in ids] == []


# ---- 裁定一律經 D6b4 的裁定表 ----------------------------------------------------------


def test_every_row_is_decided_by_the_d6b4_table(monkeypatch, rules):
    calls = []
    real = arbitration.cross_check

    def spy(rep, fc, *args, **kwargs):
        calls.append((rep, fc["id"]))
        return real(rep, fc, *args, **kwargs)

    monkeypatch.setattr(arbitration, "cross_check", spy)
    reps = _build()
    assert sorted(calls) == sorted((r["rep"], c["rule_id"]) for r in reps for c in r["checks"])

    session, judges = _three_reps(), _three_rep_judges()
    flat = {"results": [j for rows in judges.values() for j in rows], "questions": QUESTIONS}
    for r in reps:
        for c, fc in zip(r["checks"], rules.form_checks, strict=True):
            cc = real(r["rep"], fc, session, rules, flat)
            assert c["cross_check"] == {
                "status": cc.status,
                "reason_code": cc.reason_code,
                "can_say": cc.can_say,
            }


@pytest.mark.parametrize("example", REPORT_EXAMPLES, ids=lambda p: p.stem)
def test_rep_status_follows_the_contract_examples(example):
    """ok 與 undecidable 怎麼分（合約留給 D6b5 定）：照合約範例，規則量不到的列不讓整下變灰。"""
    for r in _read(example)["reps"]:
        assert rep_status(r["checks"]) == r["status"], f"{example.name} rep {r['rep']}"


# ---- 每一列的內容 -----------------------------------------------------------------------


def test_model_part_comes_from_the_matching_judge_result():
    reps = _build()
    s = load_xcheck_settings()
    row = _row(reps, "r1:upper_arm_swing")
    j = _judge(1, "q_upper_arm_swing", 0.12)
    assert row["model"] == {
        "provider": "unknown",  # 合約範例的 judge_result 沒帶 provider、model
        "model": "unknown",
        "question_id": "q_upper_arm_swing",
        "question_text": "Does the upper arm move forward or back during the curl?",
        "choice": "false",
        "probabilities": j["probabilities"],
        "probability": 0.12,  # 「是」那個答案的機率，不是 confidence
        "threshold_yes": s.high,
        "threshold_no": s.low,
        "verdict": "no",
        "judgeable": True,
        "used_frames": j["used_frames"],
    }
    assert row["cross_check"]["status"] == "agree"
    assert row["outcome"] == "ok"

    fix = _row(reps, "r3:upper_arm_swing")
    assert (fix["model"]["verdict"], fix["cross_check"]["status"], fix["outcome"]) == (
        "yes",
        "agree",
        "fix",
    )


def test_no_question_for_a_rule_means_no_model_result_and_rule_only():
    reps = _build()
    for rep, outcome in ((1, "ok"), (2, "ok"), (3, "ok")):
        row = _row(reps, f"r{rep}:eccentric_fast")  # 題庫沒有下放速度的題
        assert row["model"] is None
        assert row["cross_check"]["status"] == "no_model_result"
        assert row["outcome"] == outcome


def test_model_timeout_falls_back_to_the_rule_not_to_undecidable():
    judges = _three_rep_judges()
    timeout = _read(JUDGE_EXAMPLES / "timeout.json")
    timeout.update(rep=3, question_id="q_upper_arm_swing")
    judges[3] = [timeout, _judge(3, "q_trunk_swing", 0.1)]
    row = _row(_build(judges=judges), "r3:upper_arm_swing")
    assert row["model"] is None
    assert row["cross_check"]["status"] == "no_model_result"
    assert row["outcome"] == "fix"  # 模型掛掉時只靠規則，不全部變無法判斷


def test_judge_service_shape_without_probabilities():
    """main 上 judge_ask_rep（ROY-606）判不了時回 probabilities {}、choice null：合約要 null。"""
    judges = _three_rep_judges()
    judges[3] = [
        {
            "rep": 3,
            "question_id": "q_upper_arm_swing",
            "kind": "form",
            "choice": None,
            "probabilities": {},
            "confidence": None,
            "verdict": None,
            "judgeable": False,
            "reason": "low_visibility",
            "used_frames": ["rep3_mid"],
            "latency_ms": 12.0,
            "model": "fake/judge",
        }
    ]
    model = _row(_build(judges=judges), "r3:upper_arm_swing")["model"]
    assert (model["probabilities"], model["probability"]) == (None, None)
    assert (model["judgeable"], model["verdict"], model["model"]) == (
        False,
        "not_visible",
        "fake/judge",
    )


def test_not_judgeable_model_row_is_not_visible():
    session = _three_reps()
    _rule_check(session, 1, "elbow_flare").update(
        status="ok", reason=None, value=0.2, triggered_by=None
    )
    row = _row(_build(session=session), "r1:elbow_flare")
    assert row["model"]["judgeable"] is False
    assert row["model"]["verdict"] == "not_visible"
    assert row["cross_check"]["status"] == "not_visible"
    assert row["outcome"] == "undecidable"
    # 規則量得到、模型看不到：這一下判不了
    reps = _build(session=session)
    assert reps[0]["status"] == "undecidable"


def test_rule_part_label_unit_source_and_keyframes(rules):
    row = _row(_build(), "r1:trunk_swing")
    assert row["rule"] == {
        "feature": "trunk_swing_deg",
        "op": ">",
        "threshold": 10,
        "value": 4.1,
        "unit": "deg",
        "value_status": "proposed",
        "flagged": False,
        "triggered_by": None,
        "null_reason": None,
    }
    assert row["label"] == "Trunk swing"
    assert row["keyframes"] == ["rep1_bottom", "rep1_mid", "rep1_top"]
    units = {c["rule_id"]: c["rule"]["unit"] for c in _build()[0]["checks"]}
    assert units == {
        "upper_arm_swing": "deg",
        "trunk_swing": "deg",
        "elbow_flare": "torso_len",
        "eccentric_fast": "sec",
    }

    fc = next(f for f in rules.form_checks if f["id"] == "trunk_swing")
    dated = copy.deepcopy(rules)
    next(f for f in dated.form_checks if f["id"] == "trunk_swing")["source_read_at"] = "2026-10-29"
    row = _row(_build(rules=dated), "r1:trunk_swing")
    assert row["source"] == {"title": fc["source"], "url": fc["source"], "accessed": "2026-10-29"}


@pytest.mark.parametrize("exercise", ["bicep_curl", "squat", "shoulder_press"])
def test_every_rule_feature_gets_a_contract_unit(exercise):
    """規則檔多半還沒寫單位：照特徵名推，每條規則都要推得出合理的單位。
    名字推不出來的（肩推 0.2.0 的 top_arm_raise，會落到 ratio）由規則檔寫 unit。"""
    want = {
        "upper_arm_range_deg": "deg",
        "trunk_swing_deg": "deg",
        "elbow_hip_dx_norm_max": "torso_len",
        "eccentric_sec": "sec",
        "min_knee": "deg",
        "max_trunk_tilt": "deg",
        "trunk_shin_diff_deg": "deg",
        "hip_shoulder_rise_ratio": "ratio",
        "knee_ankle_ratio_min": "ratio",
        "top_arm_raise": "deg",
        "wrist_level_diff": "torso_len",
        "lean_back_max_deg": "deg",
        "drift_forward_deg": "deg",
    }
    fcs = load_exercise(exercise, EXERCISES_DIR).form_checks
    assert {fc["feature"]: _unit(fc, fc["feature"], {}) for fc in fcs} == {
        fc["feature"]: want[fc["feature"]] for fc in fcs
    }
    assert _unit({}, "peak_velocity_deg_s", {}) == "deg_per_sec"
    assert _unit({}, "rom_deg", {"rom_deg": "pct"}) == "pct"  # metrics_meta 優先
    assert _unit({"unit": "sec"}, "rom_deg", {"rom_deg": "pct"}) == "sec"  # 規則檔寫了就用


def test_rep_without_keyframes_gets_an_empty_list():
    session = _three_reps()
    session["keyframes"] = [k for k in session["keyframes"] if k["rep"] != 2]
    reps = _build(session=session)
    assert all(c["keyframes"] == [] for c in reps[1]["checks"])


def test_accepts_the_shapes_other_stations_store(rules):
    """規則：ExerciseRules、rules.json、standards 的 rules 文件；judge_results：以下為鍵、清單。"""
    want = _build()
    raw = _read(EXERCISES_DIR / "bicep_curl" / "rules.json")
    doc = {
        "exercise": "bicep_curl",
        "rules_version": raw["rules_version"],
        "rules": [
            {
                "rule_id": fc["id"],
                "feature": fc["feature"],
                "op": fc["op"],
                "value": fc["value"],
                "value_status": fc["value_status"],
                "source": {"url": fc["source"], "read_at": fc.get("source_read_at")},
                "applicable_views": fc["required_view"],
                "required_joints": fc["required_joints"],
                "message": fc["message"],
                "extra": {k: v for k, v in fc.items() if k == "or"},
            }
            for fc in raw["form_checks"]
        ],
        "unobservable": raw["unobservable"],
    }
    flat = [j for rows in _three_rep_judges().values() for j in rows]
    str_keys = {str(k): v for k, v in _three_rep_judges().items()}
    assert _build(rules=raw) == want
    assert _build(rules=doc) == want
    assert _build(judges=flat) == want
    assert _build(judges=str_keys) == want
    assert _build(judges={"results": flat}) == want


def test_normalize_rules_keeps_the_rule_files_unobservable_keywords():
    """ROY-785 PR5b-1：三種規則輸入都要帶上規則檔的 unobservable_keywords（弓箭步的膝內夾關鍵字）。
    改前從 dict 重建 ExerciseRules 時沒帶這欄，C2 退回全域表（knee_valgus_from_side 是空的），講膝內夾擋不到。
    standards 的 rules 文件照合約沒有這欄；文件帶了（例：之後合約加上）也要照抄。"""
    real = load_exercise("lunge", EXERCISES_DIR)
    want = real.unobservable_keywords
    assert want["knee_valgus_from_side"]  # 前提：弓箭步自己有關鍵字
    raw = _read(EXERCISES_DIR / "lunge" / "rules.json")
    doc = {
        **load_standards("lunge", EXERCISES_DIR).rules_doc(),
        "unobservable_keywords": raw["unobservable_keywords"],
    }
    session = {"reps": [], "summary": {"reps_counted": 0}}
    claim = {"id": "t", "type": "form", "text": "前膝往內夾了", "evidence": [], "rule_id": None}
    for shape, rules in (("ExerciseRules", real), ("rules.json", raw), ("standards", doc)):
        obj, _ = normalize_rules(rules)
        assert obj.unobservable_keywords == want, shape
        v = verify_claim(claim, session, obj)
        assert (v.verdict, v.check) == ("unobservable", "unobservable_topic"), (shape, v)
    # 拿 dataclass 轉成的 dict 再轉回來（50 Coach 的 asdict）：一樣
    assert normalize_rules(dataclasses.asdict(real))[0] == real


def test_provider_and_model_come_from_the_result_or_its_wrapper():
    judges = _three_rep_judges()
    judges[1] = {"provider": "openrouter", "model": "typesafe/jev-1", "results": judges[1]}
    judges[2][0]["model"] = "other/model-2"
    reps = _build(judges=judges)
    m1 = _row(reps, "r1:upper_arm_swing")["model"]
    m2 = _row(reps, "r2:upper_arm_swing")["model"]
    assert (m1["provider"], m1["model"]) == ("openrouter", "typesafe/jev-1")
    assert (m2["provider"], m2["model"]) == ("unknown", "other/model-2")


# ---- 合約形狀 -----------------------------------------------------------------------------


# rule_model_disagree.json 的 reps 是手排的（第 1 下身體晃動 11.6 度），不是由 session 範例算的
# （第 1 下 4.1 度），它的句子配不上 session 範例，所以不拿來重算。
SESSION_BASED = [p for p in REPORT_EXAMPLES if p.stem != "rule_model_disagree"]


def _judges_from(report: dict) -> dict[int, list[dict]]:
    """範例報告每一列的模型說法 → 40 站會存的 judge_result（以第幾下為鍵）。"""
    out: dict[int, list[dict]] = {}
    for rep in report["reps"]:
        for c in rep["checks"]:
            m = c["model"]
            if m and m["probabilities"]:
                p_true = m["probabilities"]["true"]
                out.setdefault(rep["rep"], []).append(_judge(rep["rep"], m["question_id"], p_true))
    return out


@pytest.mark.parametrize("example", SESSION_BASED, ids=lambda p: p.stem)
def test_session_example_reproduces_the_contract_report_reps(example, rules):
    """session 範例＋範例報告裡的模型說法 → 重算出來的每下色塊、每列裁定都和範例一樣，
    整份報告換上重算的 reps 仍過合約檢查（scripts/contract_check.py 用的 contracts.validate）。"""
    report = _read(example)
    reps = build_rep_checks(
        _read(SESSION_EXAMPLE), rules, _judges_from(report), questions=QUESTIONS
    )
    assert [(r["rep"], r["status"], r["n_issues"]) for r in reps] == [
        (r["rep"], r["status"], r["n_issues"]) for r in report["reps"]
    ]
    got = [
        (c["check_id"], c["cross_check"]["status"], c["outcome"]) for r in reps for c in r["checks"]
    ]
    want = [
        (c["check_id"], c["cross_check"]["status"], c["outcome"])
        for r in report["reps"]
        for c in r["checks"]
    ]
    assert got == want
    report["reps"] = reps
    assert contracts.validate("report", report) == []
    assert len(reps) == report["sections"]["overview"]["reps_counted"]


# ---- main 上真的題庫（ROY-608）與 Form Judge 回傳（ROY-606／607）--------------------------

BANK = _read(EXERCISES_DIR / "bicep_curl" / "questions.json")


def _service(rep: int, qid: str, probs: dict, **changes) -> dict:
    """judge_ask_rep 在 main 上回的一題（judge/models.py 的 JudgeResult.to_dict）。"""
    r = {
        "rep": rep,
        "question_id": qid,
        "kind": "form",
        "choice": max(probs, key=probs.get) if probs else None,
        "probabilities": probs,
        "confidence": max(probs.values(), default=None),
        "verdict": None,
        "judgeable": True,
        "reason": None,
        "used_frames": [f"rep{rep}_{role}" for role in ("bottom", "mid", "top")],
        "latency_ms": 1500.0,
        "model": "google/gemini-decision-1",
    }
    r.update(changes)
    return r


def _choice(none: float, slight: float, large: float, cannot_tell: float) -> dict:
    return {"none": none, "slight": slight, "large": large, "cannot_tell": cannot_tell}


def _bank_judges() -> dict[int, list[dict]]:
    seen = {"true": 0.97, "false": 0.03}
    return {
        # 第 1 下：身體晃動「沒有」只有 0.5、看不出來 0.35 → 模型沒把握（不是 no）
        1: [
            _service(1, "arm_visible", seen, kind="visibility"),
            _service(1, "upper_arm_swing", _choice(0.9, 0.06, 0.02, 0.02)),
            _service(1, "torso_swing", _choice(0.5, 0.1, 0.05, 0.35)),
        ],
        # 第 2 下：12/10 的案例，規則有旗標、模型 0.85 說沒有
        2: [
            _service(2, "arm_visible", seen, kind="visibility"),
            _service(2, "upper_arm_swing", _choice(0.88, 0.08, 0.02, 0.02)),
            _service(2, "torso_swing", _choice(0.85, 0.1, 0.03, 0.02)),
        ],
        # 第 3 下：上臂晃動規則有旗標、模型 0.8 說大幅晃動；身體看不出來
        3: [
            _service(3, "arm_visible", seen, kind="visibility"),
            _service(3, "upper_arm_swing", _choice(0.05, 0.13, 0.8, 0.02)),
            _service(3, "torso_swing", _choice(0.02, 0.01, 0.02, 0.95)),
        ],
    }


def _check_row_problems(row: dict) -> list[str]:
    """用合約檢查驗單獨一列：放進一份最小的報告形狀太麻煩，直接驗 report schema 的 check_row。"""
    report = _read(CONTRACTS / "fixtures" / "report" / "all_verified.json")
    report["reps"] = [{"rep": row["rep"], "status": "ok", "n_issues": 0, "checks": [row]}]
    return [p for p in contracts.validate("report", report) if p.startswith("$.reps")]


def test_real_question_bank_and_judge_output():
    reps = _build(questions=BANK, judges=_bank_judges())

    row = _row(reps, "r2:trunk_swing")  # 12/10：規則有旗標、模型說沒有
    assert (row["cross_check"]["status"], row["outcome"]) == ("disagree", "undecidable")
    assert row["model"]["question_id"] == "torso_swing"
    assert row["model"]["question_text"].startswith("Watch the torso")
    assert (row["model"]["probability"], row["model"]["verdict"]) == (0.03, "no")
    assert row["model"]["model"] == "google/gemini-decision-1"

    row = _row(reps, "r1:trunk_swing")  # 單選題：「有」只有 0.05，但「沒有」也不到 0.7
    assert (row["model"]["probability"], row["model"]["verdict"]) == (0.05, "uncertain")
    assert (row["cross_check"]["status"], row["outcome"]) == ("rule_only", "undecidable")

    row = _row(reps, "r3:upper_arm_swing")
    assert (row["model"]["probability"], row["model"]["verdict"]) == (0.8, "yes")
    assert (row["cross_check"]["status"], row["outcome"]) == ("agree", "fix")

    row = _row(reps, "r3:trunk_swing")  # 選了看不出來
    assert (row["model"]["judgeable"], row["model"]["verdict"]) == (False, "not_visible")
    assert (row["cross_check"]["status"], row["outcome"]) == ("not_visible", "undecidable")

    assert [(r["status"], r["n_issues"]) for r in reps] == [
        ("undecidable", 0),
        ("undecidable", 0),
        ("fix", 1),
    ]


def test_choice_question_probability_is_the_large_option_only():
    # 合約（C8，PM 12/11）：選項有 large 時只有 large 算「有」，slight 算沒有
    reps = _build(questions=BANK, judges=_bank_judges())
    rows = [c for r in reps for c in r["checks"] if (c["model"] or {}).get("probabilities")]
    assert rows
    for row in rows:
        m = row["model"]
        assert m["probability"] == m["probabilities"]["large"], row["check_id"]
        assert (m["verdict"] == "yes") == (m["probability"] >= m["threshold_yes"])
        assert m["verdict"] != "no" or m["probability"] <= m["threshold_no"]


def test_choice_probability_keeps_every_digit_of_the_model_answer():
    # 真模型（OpenRouter）回的機率位數很長；合約用 === 比 probabilities.large，不能四捨五入
    long = _choice(0.7341864482718474, 0.0729779997381724, 0.15853555188993046, 0.0343)
    judges = _bank_judges()
    judges[1][2] = _service(1, "torso_swing", long)
    reps = _build(questions=BANK, judges=judges)
    m = _row(reps, "r1:trunk_swing")["model"]
    assert m["probability"] == 0.15853555188993046


def test_verifier_sees_the_same_model_answer_as_the_rows():
    # 40 站（D1f）放進 ctx.data 的 judge_results 是 {第幾下: [judge_result]}。60 站查句子（C8）和
    # 62 站組列都拿這一份：同一下同一條規則要看到同一個模型說法，不然句子留著、列卻是 can_say false，
    # 報告過不了合約（說出口的句子不拿 can_say: false 的列當根據）。12/10 的案例：規則有旗標、模型說沒有。
    session, rules = _read(SESSION_EXAMPLE), load_exercise("bicep_curl", EXERCISES_DIR)
    by_rep = {4: [_service(4, "torso_swing", _choice(0.85, 0.1, 0.03, 0.02))]}
    claim = {
        "id": "s9",
        "text": "Your torso swung on rep 4; keep your body still.",
        "type": "form",
        "section": "to_fix",
        "evidence": [{"rep": 4, "field": "trunk_swing_deg", "value": 12.6}],
        "rule_id": "trunk_swing",
        "joint": "torso",
        "required_view": ["side", "34"],
    }
    row = _row(build_rep_checks(session, rules, by_rep), "r4:trunk_swing")
    assert (row["cross_check"]["status"], row["cross_check"]["can_say"]) == ("disagree", False)
    v = verify_claim(claim, session, rules, judge_results=by_rep)  # 60 站用的同一個函式
    assert (v.verdict, v.check, v.reason_code) == (
        "unsupported",
        "cross_model",
        "rule_model_disagree",
    )


def _row_session(tilt: float) -> dict:
    """划船的合成 session（1 下）：只有 torso_upright 一條有值，其他規則都 ok。"""
    rules = load_exercise("bent_over_row", EXERCISES_DIR)
    s = _read(SESSION_EXAMPLE)
    s["exercise"] = "bent_over_row"
    s["reps"] = [{**s["reps"][0], "exercise": "bent_over_row", "flags": ["torso_upright"]}]
    s["keyframes"] = [k for k in s["keyframes"] if k["rep"] == 1]
    s["summary"].update(reps_counted=1, reps_rejected=0)
    s["reps"][0]["rule_checks"] = [
        {
            "rule_id": fc["id"],
            "status": "ok",
            "reason": None,
            "feature": fc["feature"],
            "op": fc["op"],
            "threshold": fc["value"],
            "value": fc["value"],
            "triggered_by": None,
        }
        for fc in rules.form_checks
    ]
    _rule_check(s, 1, "torso_upright").update(status="flagged", value=tilt, triggered_by="primary")
    return s


def test_choice_options_are_read_per_question():
    # 裁定表 choice_stance.by_question：划船 torso_upright 的 upright 是「有」，共用的 map 沒有這個代號
    probs = {"near_parallel": 0.1, "about_45": 0.1, "upright": 0.75, "cannot_tell": 0.05}
    judges = [_service(1, "torso_upright", probs)]
    reps = build_rep_checks(
        _row_session(20.0), load_exercise("bent_over_row", EXERCISES_DIR), judges
    )
    row = _row(reps, "r1:torso_upright")
    assert (row["model"]["probability"], row["model"]["verdict"]) == (0.75, "yes")
    assert (row["cross_check"]["status"], row["outcome"]) == ("agree", "fix")
    assert _check_row_problems(row) == []


def test_arm_not_visible_makes_every_model_row_not_visible():
    # Form Judge 的做法（judge/service.py）：可見性題「是」低於 GC_JUDGE_VISIBLE_MIN，
    # 這一下的判斷題都回空白結果，judgeable false、reason not_visible
    blank = {"judgeable": False, "reason": "not_visible"}
    judges = _bank_judges()
    judges[2] = [
        _service(2, "arm_visible", {"true": 0.1, "false": 0.9}, kind="visibility"),
        _service(2, "upper_arm_swing", {}, **blank),
        _service(2, "torso_swing", {}, **blank),
    ]
    reps = _build(questions=BANK, judges=judges)
    for rule_id in ("upper_arm_swing", "trunk_swing"):
        row = _row(reps, f"r2:{rule_id}")
        assert (row["model"]["judgeable"], row["model"]["verdict"]) == (False, "not_visible")
        assert row["model"]["probabilities"] is None
        assert _check_row_problems(row) == []
        assert (row["cross_check"]["status"], row["cross_check"]["reason_code"]) == (
            "not_visible",
            "model_cannot_see",
        )


def test_rows_from_the_real_bank_pass_the_contract_check():
    reps = _build(questions=BANK, judges=_bank_judges())
    problems = [p for r in reps for c in r["checks"] for p in _check_row_problems(c)]
    assert problems == []


# ---- 62 站 -------------------------------------------------------------------------------


def _station():
    return next(s for s in load_stations() if s.name == "rep_checks")


def _ctx(report: dict) -> JobContext:
    ctx = JobContext(job_id="job-690", exercise="bicep_curl")
    ctx.data.update(
        session=_three_reps(),
        rules=load_exercise("bicep_curl", EXERCISES_DIR),
        questions=QUESTIONS,
        judge_results=_three_rep_judges(),
    )
    ctx.report.update(report)
    return ctx


def test_station_runs_after_the_verifier_and_before_the_fallback_report():
    ls = _station()
    assert ls.stage == 62
    assert ls.station.display_name == "Rep checks"


def test_station_skips_while_the_report_is_still_empty():
    st = _station().station
    assert st.skip_if(_ctx({})) is True
    assert st.skip_if(_ctx({"summary": "x", "reps": []})) is False


def test_station_writes_reps_into_the_report():
    ctx = _ctx({"summary": "x", "reps": []})
    asyncio.run(_station().station.run(ctx))
    assert ctx.report["reps"] == _build()
    assert ctx.report["summary"] == "x"  # 別段不動


@pytest.mark.parametrize("missing", ["session", "rules"])
def test_station_without_its_inputs_fails_loudly(missing):
    ctx = _ctx({"summary": "x", "reps": []})
    del ctx.data[missing]
    with pytest.raises(StationError) as e:
        asyncio.run(_station().station.run(ctx))
    assert e.value.code == "missing_input"
    assert ctx.report["reps"] == []


class _SessionTool:
    """假的唯讀 MCP 呼叫器：session_get_session 回 structured_content 是 value 的結果，記下每次呼叫。"""

    def __init__(self, value, job_id: str = "job-690"):
        self.job_id = job_id
        self.value = value
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name, args, timeout=None):
        self.calls.append((name, args))
        return SimpleNamespace(structured_content=self.value, meta=None, content=[])


def _live_ctx(tool: _SessionTool) -> JobContext:
    """即時模式（options.start_from_session）、40 站沒放 session：62 自己經唯讀 MCP 取（ROY-785）。"""
    ctx = JobContext(
        job_id="job-690",
        exercise="bicep_curl",
        options={"start_from_session": "s_live"},
        mcp_readonly=tool,
    )
    ctx.data.update(rules=load_exercise("bicep_curl", EXERCISES_DIR), questions=QUESTIONS)
    ctx.report.update({"summary": "x", "reps": []})
    return ctx


def test_station_fetches_the_started_session_when_ctx_has_none():
    tool = _SessionTool(_three_reps())
    ctx = _live_ctx(tool)
    asyncio.run(_station().station.run(ctx))
    assert tool.calls == [("session_get_session", {"session_id": "s_live"})]
    assert ctx.data["session"] == _three_reps()
    assert len(ctx.report["reps"]) == 3


@pytest.mark.parametrize("value", [["not", "a", "session"], "oops", 3, None])
def test_station_rejects_a_fetched_session_that_is_not_an_object(value):
    """取回的不是物件（ROY-785 PR5a）：丟 bad_session，不把它放進 ctx.data、不寫 reps。
    改前直接放進 ctx.data，後面才在 report_rules 或 missing_input 出錯，原因看不出是取回的 session 不對。"""
    tool = _SessionTool(value)
    ctx = _live_ctx(tool)
    with pytest.raises(StationError) as e:
        asyncio.run(_station().station.run(ctx))
    assert e.value.code == "bad_session", (e.value.code, e.value)
    assert "session" not in ctx.data
    assert ctx.report["reps"] == []


@pytest.mark.parametrize("who", ["beginner", "injured", "advanced"])
def test_station_fills_the_d6a_report_and_the_whole_report_passes_the_contract(who):
    """D6a（station 50）寫報告時 reps 留空；station 62 填上之後整份過合約，句子的 check_id 都有列。"""
    session, judges = coach_data.contract_session(), coach_data.judge_results()
    rules = coach_data.load(coach_data.RULES)  # D6a 只收 dict 形狀（rules.json 原文）
    draft = build_candidates(session, rules, judges, coach_data.policy(who), coach_data.rest())
    ctx = JobContext(job_id="job-690", exercise="bicep_curl")
    ctx.data.update(session=session, rules=rules, judge_results=judges)
    ctx.report = draft.to_report()
    assert ctx.report["reps"] == []

    asyncio.run(_station().station.run(ctx))

    assert contracts.validate("report", ctx.report) == []
    rows = {c["check_id"]: c for r in ctx.report["reps"] for c in r["checks"]}
    cited = [
        cid
        for k in ("claims", "removed", "omitted")
        for s in ctx.report[k]
        for cid in s["check_ids"]
    ]
    assert cited and set(cited) <= set(rows)
    # 「要改的」句子指到的列，規則那一邊都有旗標
    to_fix = set(ctx.report["sections"]["to_fix"])
    for s in ctx.report["claims"]:
        if s["id"] in to_fix:
            assert any(rows[cid]["rule"]["flagged"] for cid in s["check_ids"]), s["id"]


@pytest.mark.parametrize("who", ["beginner", "injured", "advanced"])
def test_rule_only_flag_is_spoken_in_to_fix_when_the_row_says_fix(who):
    """PM 12/11 17:36：疊合實測 8 下的清單都是 eccentric_fast＝Fix，To fix 卻是「Nothing to fix」。

    662 的 session：rule_checks 是 []、eccentric_sec 不在每下的頂層（計次核心只拿來立旗標）。
    eccentric_fast 沒有模型題（只有規則在查）：規則判有，就要進 To fix，依據是「只有規則」
    （basis.kind＝rule、列的 cross_check＝no_model_result），而且整份走過 60 站查核、62 站填列後過合約。
    """
    session, judges = coach_data.contract_session(), coach_data.judge_results()
    for row in session["reps"]:
        row["rule_checks"] = []
    rules_doc = coach_data.load(coach_data.RULES)
    draft = build_candidates(session, rules_doc, judges, coach_data.policy(who), coach_data.rest())
    checked = asyncio.run(
        verify_report(
            draft.to_report(),
            session,
            load_exercise("bicep_curl", EXERCISES_DIR),
            rewriter=None,
            judge_results=judges,
        )
    )
    ctx = JobContext(job_id="job-690", exercise="bicep_curl")
    ctx.data.update(session=session, rules=rules_doc, judge_results=judges)
    ctx.report = checked.report
    asyncio.run(_station().station.run(ctx))
    report = ctx.report

    assert contracts.validate("report", report) == []
    rows = {c["check_id"]: c for r in report["reps"] for c in r["checks"]}
    row = rows["r5:eccentric_fast"]
    assert (row["outcome"], row["cross_check"]["status"]) == ("fix", "no_model_result")
    assert not [e for e in report["errors"] if e["rule_id"] == "eccentric_fast"]
    to_fix = [c for c in report["claims"] if c["id"] in report["sections"]["to_fix"]]
    ecc = [c for c in to_fix if c["rule_id"] == "eccentric_fast"]
    if who == "beginner":
        # 名額 2：身體晃動、上臂晃動排在前面；離心太快照 D6a 放 omitted（被名額擠掉，不是消失）
        assert len(to_fix) == report["policy"]["max_to_fix"] == 2
        assert {
            "rule_id": "eccentric_fast",
            "check_ids": ["r5:eccentric_fast"],
            "reason": "over_quota",
        } in report["omitted"]
        return
    assert ecc and ecc[0]["check_ids"] == ["r5:eccentric_fast"]
    assert ecc[0]["basis"]["kind"] == "rule" and ecc[0]["basis"]["model"] is None
    assert ecc[0]["evidence"] == [{"rep": 5, "field": "flags", "value": "eccentric_fast"}]
    assert ecc[0]["verifier"]["status"] == "verified"
    # 說出口的句子不拿 can_say: false 的列當根據（Zod 的跨欄位規則，這裡直接查）
    for c in report["claims"]:
        assert all(rows[cid]["cross_check"]["can_say"] for cid in c["check_ids"]), c["id"]
