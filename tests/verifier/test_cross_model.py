"""ROY-683（D6b4）步驟 1：C8 交叉查核。規則和決策模型一致才講，對不上就無法判斷。

judge_result 照 C1 步驟 2 的欄位（rep、question_id、type、choice、probabilities、confidence、
verdict、used_frames、latency_ms、judgeable、status、cost_usd）。C1 步驟 2 還沒合併，
範例先寫在這裡；數字照 12/10 的真實案例（Gemini 看第 2 下答「身體沒晃」0.80）。
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.verifier import arbitration
from groundedcoach.verifier.arbitration import (
    DOC_PATH,
    cross_check,
    doc_block,
    load_table,
    render_markdown,
)
from groundedcoach.verifier.checks import CheckContext, form_check, list_checks
from groundedcoach.verifier.outcome import to_status
from groundedcoach.verifier.rules_verifier import run_checks, verify_claim
from groundedcoach.verifier.settings import XCheckSettings, load_xcheck_settings

REAL = Path(__file__).parent.parent / "fixtures" / "verifier" / "real_1210"

# C1 步驟 2 的 judge_result 欄位；choice 題（X5 的 torso_swing 對到規則 trunk_swing）
JUDGE_EXAMPLE = {
    "rep": 1,
    "question_id": "torso_swing",
    "type": "choice",
    "choice": "none",
    "probabilities": {"none": 0.80, "slight": 0.10, "large": 0.05, "cannot_tell": 0.05},
    "confidence": 0.80,
    "verdict": "no",
    "used_frames": ["rep1_bottom", "rep1_mid", "rep1_top"],
    "latency_ms": 640,
    "judgeable": True,
    "status": "ok",
    "cost_usd": 0.0001415,
}
VISIBLE = {
    **JUDGE_EXAMPLE,
    "question_id": "arm_visible",
    "type": "noul",
    "choice": "true",
    "probabilities": {"true": 0.82, "false": 0.18},
    "confidence": 0.82,
    "verdict": "yes",
}
QUESTIONS = [
    {"question_id": "arm_visible", "maps_to_rule": None},
    {"question_id": "torso_swing", "maps_to_rule": "trunk_swing"},
]

# 12/10 的樣子：規則標了身體晃動，句子拿實際觸發的「或」條件當證據，C1-C7 都會過
CLAIM_1210 = {
    "id": "x1210",
    "text": "Your torso swung on rep 1; keep your body still and move only at the elbow.",
    "type": "form",
    "section": "to_fix",
    "evidence": [{"rep": 1, "field": "shoulder_shift_norm", "value": 0.12}],
    "rule_id": "trunk_swing",
    "joint": "torso",
    "required_view": ["side", "34"],
}
# 「沒問題」的句子：放在做得好的那一段，引用沒過門檻的數字
CLAIM_OK = {
    **CLAIM_1210,
    "id": "ok",
    "text": "Your torso stayed still on rep 1.",
    "section": "did_well",
    "evidence": [{"rep": 1, "field": "trunk_swing_deg", "value": 7.2}],
}


def judge(**kw) -> dict:
    out = copy.deepcopy(JUDGE_EXAMPLE)
    out.update(kw)
    return out


def bundle(*results: dict) -> dict:
    return {"results": list(results), "questions": QUESTIONS}


MODEL = {  # 模型狀態 → 那一題的結果
    "yes": judge(
        choice="large",
        probabilities={"none": 0.05, "slight": 0.05, "large": 0.85, "cannot_tell": 0.05},
    ),
    "no": judge(),
    "uncertain": judge(
        choice="none",
        probabilities={"none": 0.60, "slight": 0.30, "large": 0.05, "cannot_tell": 0.05},
    ),
    "cannot_see": judge(judgeable=False),
    "no_result": judge(status="timeout", choice=None, probabilities={}),
}


@pytest.fixture
def session():
    return json.loads((REAL / "session.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


@pytest.fixture(autouse=True)
def _default_thresholds(monkeypatch):
    monkeypatch.delenv("GC_XCHECK_HIGH", raising=False)
    monkeypatch.delenv("GC_XCHECK_LOW", raising=False)


def set_rule_state(session: dict, state: str, rep: int = 1) -> dict:
    row = session["reps"][rep - 1]
    if state == "flagged":
        row["flags"] = ["trunk_swing"]
    elif state == "not_flagged":
        row["flags"] = []
    else:  # not_applicable：這一下的視角不在 trunk_swing 的 required_view（side／34）
        row["view"] = "front"
    return session


def _cc(session, rules, results, rep=1):
    return cross_check(rep, form_check(rules, "trunk_swing"), session, rules, results)


# ---- 驗收 1：裁定表逐列（15 列，每列一個範例）----
@pytest.mark.parametrize("row", load_table()["rows"], ids=lambda r: f"{r['rule']}-x-{r['model']}")
def test_every_table_row(row, session, rules):
    set_rule_state(session, row["rule"])
    cc = _cc(session, rules, bundle(MODEL[row["model"]]))
    print(row["rule"], row["model"], "=>", cc.status, cc.verdict, cc.reason_code, cc.can_say)
    assert (cc.rule.state, cc.model.state) == (row["rule"], row["model"])
    assert (cc.status, cc.verdict, cc.reason_code, cc.can_say, cc.basis_kind) == (
        row["status"],
        row["verdict"],
        row["reason_code"],
        row["can_say"],
        row["basis"],
    )


def test_flagged_and_model_yes_can_say_with_basis(session, rules):
    v = verify_claim(CLAIM_1210, session, rules, judge_results=bundle(MODEL["yes"]))
    assert v.verdict == "supported"
    b = _cc(session, rules, bundle(MODEL["yes"])).basis()
    print("basis =>", json.dumps(b, ensure_ascii=False))
    assert b["kind"] == "both"
    assert b["rule"]["rule_id"] == "trunk_swing" and b["rule"]["flagged"] is True
    assert b["model"]["probability"] == 0.85 and b["model"]["threshold"] == 0.7
    assert (b["model"]["threshold_yes"], b["model"]["threshold_no"]) == (0.7, 0.3)


def test_not_flagged_and_model_no_can_say_no_problem(session, rules):
    set_rule_state(session, "not_flagged")
    v = verify_claim(CLAIM_OK, session, rules, judge_results=bundle(MODEL["no"]))
    assert v.verdict == "supported"
    cc = _cc(session, rules, bundle(MODEL["no"]))
    assert (cc.status, cc.can_say, cc.basis()["kind"]) == ("agree", True, "both")


def test_flagged_but_model_says_no_is_disagree(session, rules):
    v = verify_claim(CLAIM_1210, session, rules, judge_results=bundle(MODEL["no"]))
    print("disagree =>", v)
    assert (v.verdict, v.check, v.reason_code) == (
        "unsupported",
        "cross_model",
        "rule_model_disagree",
    )
    assert "shoulder_shift_norm=0.12" in v.detail  # 規則的值
    assert "0.80" in v.detail and "threshold 0.70" in v.detail  # 模型的機率與門檻
    assert "model-returned option probability" in v.detail
    assert to_status(v).reason_code == "rule_model_disagree"


def test_not_flagged_but_model_says_yes_is_disagree(session, rules):
    set_rule_state(session, "not_flagged")
    v = verify_claim(CLAIM_OK, session, rules, judge_results=bundle(MODEL["yes"]))
    assert (v.verdict, v.check, v.reason_code) == (
        "unsupported",
        "cross_model",
        "rule_model_disagree",
    )
    assert "0.85" in v.detail


def test_probability_between_thresholds_is_uncertain(session, rules):
    v = verify_claim(CLAIM_1210, session, rules, judge_results=bundle(MODEL["uncertain"]))
    assert (v.verdict, v.check, v.reason_code) == ("unsupported", "cross_model", "model_uncertain")
    assert "0.60" in v.detail


@pytest.mark.parametrize(
    "results",
    [
        bundle(judge(judgeable=False)),  # 模型標不可判
        bundle(judge(choice="cannot_tell")),  # 選了看不出來
        bundle(
            {**VISIBLE, "choice": "false", "probabilities": {"true": 0.35, "false": 0.65}}, judge()
        ),
        bundle({**VISIBLE, "judgeable": False}, judge()),  # 可見性題不過
    ],
    ids=["not_judgeable", "cannot_tell", "visibility_false", "visibility_not_judgeable"],
)
def test_model_cannot_see_is_unobservable(results, session, rules):
    v = verify_claim(CLAIM_1210, session, rules, judge_results=results)
    assert (v.verdict, v.check, v.reason_code) == (
        "unobservable",
        "cross_model",
        "model_cannot_see",
    )


def test_visibility_does_not_touch_rules_the_model_was_not_asked(session, rules):
    hidden = bundle({**VISIBLE, "choice": "false"}, judge())  # 只問了 torso_swing
    flare = cross_check(1, form_check(rules, "eccentric_fast"), session, rules, hidden)
    assert (flare.model.state, flare.status) == ("no_result", "no_model_result")


def test_visibility_passed_does_not_block(session, rules):
    v = verify_claim(CLAIM_1210, session, rules, judge_results=bundle(VISIBLE, MODEL["yes"]))
    assert v.verdict == "supported"


@pytest.mark.parametrize(
    "results",
    [
        None,
        [],
        bundle(judge(status="timeout", choice=None, probabilities={})),
        bundle(judge(status="unavailable")),
        bundle(judge(rep=2)),  # 這一下沒有結果
        bundle(judge(choice="slight", probabilities={"slight": 0.9})),  # 選項還沒對到有／沒有
        {"q1": 0.9},  # 不認得的形狀
    ],
    ids=["none", "empty", "timeout", "unavailable", "other_rep", "unmapped_choice", "garbage"],
)
def test_model_down_falls_back_to_rule_only(results, session, rules):
    v = verify_claim(CLAIM_1210, session, rules, judge_results=results)
    assert v.verdict == "supported"  # 不因為模型掛掉就變無法判斷
    cc = _cc(session, rules, results)
    assert (cc.status, cc.can_say) == ("no_model_result", True)
    b = cc.basis()
    assert b["kind"] == "rule" and b["model"] is None
    assert b["note"].startswith("no model result, rule only")


def test_model_down_does_not_turn_everything_undecidable(session, rules):
    claims = json.loads((REAL / "claims.json").read_text(encoding="utf-8"))["claims"]
    down = bundle(*(judge(rep=r, status="timeout") for r in range(1, 7)))
    for c in [*claims, CLAIM_1210]:
        assert verify_claim(c, session, rules, judge_results=down) == verify_claim(
            c, session, rules
        )


# ---- 驗收 2：先紅後綠（拿掉 c8 ⇒ supported；加上 ⇒ unsupported、cross_model）----
def test_red_without_c8_green_with_c8(session, rules):
    results = bundle(MODEL["no"])
    ctx = CheckContext(session=session, rules=rules, judge_results=results)
    without = [c for c in list_checks() if c.id != "cross_model"]
    red = run_checks(CLAIM_1210, ctx, without)
    print("without c8 =>", red)
    assert (red.verdict, red.check) == ("supported", "all")
    ctx = CheckContext(session=session, rules=rules, judge_results=results)
    green = run_checks(CLAIM_1210, ctx, list_checks())
    print("with c8 =>", green)
    assert (green.verdict, green.check, green.reason_code) == (
        "unsupported",
        "cross_model",
        "rule_model_disagree",
    )


def test_c8_reason_codes_are_listed():
    from groundedcoach.verifier.outcome import REASON_CODES

    for code in ("rule_model_disagree", "model_uncertain", "model_cannot_see", "rule_cannot_see"):
        assert code in REASON_CODES


def test_c8_file_placement():
    c8 = next(c for c in list_checks() if c.id == "cross_model")
    assert c8.num == 8 and c8.path.name == "c8_cross_model.py"
    assert c8.applies_to == frozenset({"form", "tempo"})
    assert [c.id for c in list_checks()][-1] == "cross_model"


# ---- 只用被選項目的機率，不用 confidence ----
@pytest.mark.parametrize("confidence", [0.0, None, 0.99])
def test_confidence_is_ignored(confidence, session, rules):
    r = judge(choice="none", probabilities={"none": 0.60, "large": 0.40}, confidence=confidence)
    cc = _cc(session, rules, bundle(r))
    assert (cc.model.state, cc.model.probability) == ("uncertain", 0.60)


def test_noul_question_uses_chosen_option_probability(session, rules):
    r = judge(
        type="noul", choice="false", probabilities={"true": 0.2, "false": 0.8}, confidence=0.0
    )
    cc = _cc(session, rules, bundle(r))
    assert (cc.model.state, cc.model.probability, cc.status) == ("no", 0.8, "disagree")


# ---- 多下：取最嚴重的一下 ----
def test_multiple_reps_take_the_worst(session, rules):
    claim = {
        **CLAIM_1210,
        "evidence": [*CLAIM_1210["evidence"], {"rep": 2, "field": "trunk_swing_deg", "value": 6.8}],
    }
    results = bundle(MODEL["yes"], judge(rep=2))  # 第 1 下一致、第 2 下模型說沒有
    ccs = arbitration.cross_check_claim(
        claim, form_check(rules, "trunk_swing"), session, rules, results
    )
    assert [c.status for c in ccs] == ["agree", "disagree"]
    worst = arbitration.combine(ccs)
    assert worst.rep == 2 and worst.reason_code == "rule_model_disagree"


def test_claims_outside_scope_get_no_opinion(session, rules):
    c8 = next(c for c in list_checks() if c.id == "cross_model")
    ctx = CheckContext(session=session, rules=rules, judge_results=bundle(MODEL["no"]))
    assert c8.run({**CLAIM_1210, "rule_id": None}, ctx) is None
    assert c8.run({**CLAIM_1210, "rule_id": "made_up"}, ctx) is None  # 交給 C4
    assert c8.run({**CLAIM_1210, "evidence": []}, ctx) is None  # 交給 C5


# ---- 題目對到規則 ----
def test_question_map_from_questions_file(tmp_path, monkeypatch, session, rules):
    d = tmp_path / "bicep_curl"
    d.mkdir()
    doc = {
        "exercise": "bicep_curl",
        "questions_version": "0.1.0",
        "questions": [
            {"id": "torso_swing", "maps_to_rule": "trunk_swing"},
            {"id": "arm_visible", "maps_to_rule": None},
        ],
    }
    (d / "questions.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))
    assert _cc(session, rules, [MODEL["no"]]).status == "disagree"


def test_question_map_without_file_uses_same_name(tmp_path, monkeypatch, session, rules):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))  # 沒有 questions.json
    assert _cc(session, rules, [MODEL["no"]]).status == "no_model_result"  # torso_swing 對不到
    assert _cc(session, rules, [judge(question_id="trunk_swing")]).status == "disagree"


def test_question_mapped_to_nothing_is_not_used(session, rules):
    results = {
        "results": [judge(question_id="trunk_swing")],
        "questions": [
            {"question_id": "trunk_swing", "maps_to_rule": None},
        ],
    }
    assert _cc(session, rules, results).status == "no_model_result"


def test_rule_checks_unobservable_is_not_applicable(session, rules):
    session["reps"][0]["rule_checks"] = [
        {
            "rule_id": "trunk_swing",
            "status": "unobservable",
            "reason": "joint_out_of_frame",
            "feature": "trunk_swing_deg",
            "op": ">",
            "threshold": 10,
            "value": None,
            "triggered_by": None,
        }
    ]
    v = verify_claim(CLAIM_1210, session, rules, judge_results=bundle(MODEL["yes"]))
    assert (v.verdict, v.check, v.reason_code) == ("unobservable", "cross_model", "rule_cannot_see")
    assert "joint_out_of_frame" in v.detail


def test_rule_checks_take_precedence_over_flags(session, rules):
    session["reps"][0]["rule_checks"] = [
        {
            "rule_id": "trunk_swing",
            "status": "ok",
            "reason": None,
            "feature": "trunk_swing_deg",
            "op": ">",
            "threshold": 10,
            "value": 7.2,
            "triggered_by": None,
        }
    ]
    assert _cc(session, rules, bundle(MODEL["no"])).status == "agree"


# ---- 驗收 3：文件和程式同一份表 ----
def test_doc_table_is_generated_from_json():
    text = DOC_PATH.read_text(encoding="utf-8")
    assert doc_block(text) == render_markdown()
    assert arbitration.main(["--check"]) == 0


def test_editing_only_the_doc_is_caught():
    text = DOC_PATH.read_text(encoding="utf-8")
    edited = text.replace("`rule_model_disagree` | 不能", "`rule_model_disagree` | 能", 1)
    assert edited != text
    assert doc_block(edited) != render_markdown()


def test_table_must_cover_every_pair():
    t = copy.deepcopy(load_table())
    t["rows"].pop()
    with pytest.raises(GCError, match="every rule × model pair"):
        arbitration._validate_table(t)


def test_doc_says_proposed_and_not_calibrated():
    text = DOC_PATH.read_text(encoding="utf-8")
    assert "proposed" in text and "還沒校正" in text
    assert "模型回傳的選項機率" in text


# ---- 驗收 4：門檻可設定；高小於低 ⇒ 啟動報錯 ----
def test_threshold_defaults():
    s = load_xcheck_settings()
    assert (s.high, s.low, s.threshold_no) == (0.7, 0.3, 0.7)


def test_thresholds_from_env(monkeypatch, session, rules):
    monkeypatch.setenv("GC_XCHECK_HIGH", "0.9")
    assert _cc(session, rules, bundle(MODEL["yes"])).model.state == "uncertain"  # 0.85 < 0.9
    monkeypatch.setenv("GC_XCHECK_LOW", "0.1")
    cc = _cc(session, rules, bundle(MODEL["no"]))  # 選沒有要 ≥ 0.9，0.80 不夠
    assert (cc.model.state, cc.model.threshold) == ("uncertain", 0.9)


@pytest.mark.parametrize(
    ("high", "low", "msg"),
    [
        ("0.2", "0.5", "must not be below"),
        ("abc", "", "must be a number"),
        ("1.5", "", "between 0 and 1"),
    ],
)
def test_bad_thresholds_raise(monkeypatch, high, low, msg):
    monkeypatch.setenv("GC_XCHECK_HIGH", high)
    monkeypatch.setenv("GC_XCHECK_LOW", low)
    with pytest.raises(GCError, match=msg):
        load_xcheck_settings()


def test_high_below_low_fails_at_startup():
    env = {**os.environ, "GC_XCHECK_HIGH": "0.2", "GC_XCHECK_LOW": "0.5"}
    p = subprocess.run(
        [sys.executable, "-c", "import groundedcoach.verifier.rules_verifier"],
        env=env,
        capture_output=True,
        text=True,
    )
    print(p.stderr.strip().splitlines()[-1])
    assert p.returncode != 0
    assert "GC_XCHECK_HIGH (0.2) must not be below GC_XCHECK_LOW (0.5)" in p.stderr


def test_equal_thresholds_are_allowed():
    assert XCheckSettings(high=0.5, low=0.5).threshold_no == 0.5


# ---- 驗收 5：C5 認 metrics. 與 judge. 開頭的欄位 ----
def _c5():
    return next(c for c in list_checks() if c.id == "evidence")


def _ev(field, value, rep=1):
    return {**CLAIM_1210, "evidence": [{"rep": rep, "field": field, "value": value}]}


@pytest.fixture
def metric_session(session):
    session["reps"][0]["metrics"] = {
        "rom_deg": 118.0,
        "tempo_eccentric_sec": 1.42,
        "lr_diff_deg": None,
    }
    return session


@pytest.mark.parametrize(
    ("field", "value", "expect"),
    [
        ("metrics.rom_deg", 118, None),
        ("metrics.tempo_eccentric_sec", 1.40, None),  # 相對誤差 10% 內
        ("metrics.lr_diff_deg", None, None),
        ("metrics.rom_deg", 90, "rep 1 metrics.rom_deg: claimed 90, table 118.0"),
        ("metrics.lr_diff_deg", 3.0, "claimed 3.0, table None"),
        ("metrics.made_up", 1, "unknown field 'metrics.made_up'"),
        ("judge.torso_swing", 0.80, None),  # 被選項目的機率
        ("judge.torso_swing", 0.81, None),  # ±0.02
        ("judge.torso_swing", "none", None),  # 字串 ⇒ 對 choice
        ("judge.torso_swing.large", 0.05, None),
        ("judge.torso_swing", 0.60, "claimed 0.6, table 0.8"),
        ("judge.torso_swing", "large", "claimed 'large', table 'none'"),
        ("judge.torso_swing.bogus", 0.1, "unknown field 'judge.torso_swing.bogus'"),
        ("judge.elbow_flare", 0.5, "no judge result for rep 1 question 'elbow_flare'"),
    ],
)
def test_c5_new_fields(field, value, expect, metric_session, rules):
    ctx = CheckContext(session=metric_session, rules=rules, judge_results=bundle(MODEL["no"]))
    r = _c5().run(_ev(field, value), ctx)
    if expect is None:
        assert r is None
    else:
        assert r[0] == "contradicted" and expect in r[1]


def test_c5_new_fields_rep_checks(metric_session, rules):
    ctx = CheckContext(session=metric_session, rules=rules, judge_results=bundle(MODEL["no"]))
    assert _c5().run(_ev("metrics.rom_deg", 118, rep=9), ctx)[1] == "rep 9 not in table"
    assert "no judge result for rep 9" in _c5().run(_ev("judge.torso_swing", 0.8, rep=9), ctx)[1]
    assert (
        _c5().run(_ev("metrics.rom_deg", 118, rep=[1]), ctx)[1] == "unknown field 'metrics.rom_deg'"
    )


def test_c5_metric_mismatch_goes_through_verify_claim(metric_session, rules):
    v = verify_claim(_ev("metrics.rom_deg", 90), metric_session, rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")
