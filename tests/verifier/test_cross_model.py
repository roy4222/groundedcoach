"""ROY-683（D6b4）步驟 1：C8 交叉查核。規則和決策模型一致才講，對不上就無法判斷。

模型結果兩種形狀都測：
- C1 合約的 judge_result（type、status、cost_usd…）：下面的範例每一個都過合約 schema 驗證，
  另外直接讀 contracts/fixtures/judge_result/ 的範例檔；
- Form Judge（D3a）真的回傳（kind、reason，沒有 status）：用 judge.service.ask_rep 配
  寫好答案的假模型、真的彎舉題庫產生。
數字照 12/10 的真實案例（Gemini 看第 2 下答「身體沒晃」0.80）。
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import anyio
import pytest

from groundedcoach import contracts
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.judge import models as judge_models
from groundedcoach.judge import service as judge_service
from groundedcoach.judge.models import ProviderAnswer, ProviderReply
from groundedcoach.judge.providers import JudgeProvider
from groundedcoach.judge.settings import JudgeSettings
from groundedcoach.standards import list_exercises, load_standards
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
CONTRACT_JUDGE = REPO_ROOT / "contracts" / "fixtures" / "judge_result"
JUDGE_SESSION = REPO_ROOT / "contracts" / "fixtures" / "session" / "bicep_curl.json"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 假的小 JPEG；假模型不解碼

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
    {"question_id": "arm_visible", "type": "noul", "maps_to_rule": None},
    {"question_id": "torso_swing", "type": "choice", "maps_to_rule": "trunk_swing"},
]
# 合約的逾時：沒有選項、機率、信心
TIMEOUT = {
    "status": "timeout",
    "choice": None,
    "probabilities": None,
    "confidence": None,
    "verdict": None,
    "judgeable": False,
    "cost_usd": None,
}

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
    # 「有」0.40 落在 0.3 和 0.7 中間（ROY-759 前這裡是 none 0.60、slight 0.30：none＋slight 0.90
    # 照合約是沒有，只看被選項目才會是沒把握，就是 12/13 報告前後矛盾的那個情況）
    "uncertain": judge(
        choice="none",
        probabilities={"none": 0.45, "slight": 0.10, "large": 0.40, "cannot_tell": 0.05},
    ),
    "cannot_see": judge(judgeable=False, verdict="not_visible"),
    "no_result": judge(**TIMEOUT),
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
    assert b["model"]["chosen_probability"] == 0.85 and b["model"]["threshold"] == 0.7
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
    assert "P(yes) 0.40" in v.detail


@pytest.mark.parametrize(
    "results",
    [
        bundle(judge(judgeable=False, verdict="not_visible")),  # 模型標不可判
        bundle(judge(choice="cannot_tell")),  # 選了看不出來
        bundle(
            {**VISIBLE, "choice": "false", "probabilities": {"true": 0.35, "false": 0.65}}, judge()
        ),
        bundle({**VISIBLE, "judgeable": False, "verdict": "not_visible"}, judge()),  # 可見性題不過
        bundle(judge(judgeable=False, reason="not_visible")),  # D3a：整下看不到
    ],
    ids=[
        "not_judgeable",
        "cannot_tell",
        "visibility_false",
        "visibility_not_judgeable",
        "d3a_not_visible",
    ],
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
        bundle(judge(**TIMEOUT)),
        bundle(judge(**{**TIMEOUT, "status": "unavailable"})),
        bundle(judge(rep=2)),  # 這一下沒有結果
        bundle(judge(choice="medium", probabilities={"medium": 0.9})),  # 選項沒對到有／沒有
        {"q1": 0.9},  # 不認得的形狀
        *(
            bundle(judge(judgeable=False, reason=r, choice=None, probabilities={}))
            for r in ("timeout", "provider_error", "bad_response", "view_not_supported")
        ),  # D3a：模型掛了、回錯格式、這個角度沒問
        bundle(  # D3a：可見性題本身回錯格式 ⇒ 整下 bad_response，不算看不到
            {**VISIBLE, "judgeable": False, "reason": "bad_response", "choice": None},
            judge(judgeable=False, reason="bad_response", choice=None, probabilities={}),
        ),
    ],
    ids=[
        "none",
        "empty",
        "timeout",
        "unavailable",
        "other_rep",
        "unmapped_choice",
        "garbage",
        "d3a_timeout",
        "d3a_provider_error",
        "d3a_bad_response",
        "d3a_view_not_supported",
        "d3a_visibility_bad_response",
    ],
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
    down = bundle(*(judge(rep=r, **TIMEOUT) for r in range(1, 7)))
    for c in [*claims, CLAIM_1210]:
        assert verify_claim(c, session, rules, judge_results=down) == verify_claim(
            c, session, rules
        )


# ---- 合約範例：每個例子都過 C1 的 judge_result schema；合約的範例檔直接讀 ----
def test_examples_here_follow_the_contract():
    for name, r in [("judge", JUDGE_EXAMPLE), ("visible", VISIBLE), *MODEL.items()]:
        assert contracts.validate("judge_result", r) == [], name


@pytest.mark.parametrize(
    "name, state, status",
    [
        ("noul_ok", "yes", "agree"),
        ("not_visible", "cannot_see", "not_visible"),
        ("timeout", "no_result", "no_model_result"),
        ("choice_ok", "no_result", "no_model_result"),  # tucked 沒列在選項對照表
        ("score_null_confidence", "no_result", "no_model_result"),  # 等級題的選項是數字
    ],
)
def test_contract_judge_result_fixtures(name, state, status, session, rules):
    r = json.loads((CONTRACT_JUDGE / f"{name}.json").read_text(encoding="utf-8"))
    assert contracts.validate("judge_result", r) == []
    q = {"question_id": r["question_id"], "type": r["type"], "maps_to_rule": "trunk_swing"}
    cc = _cc(session, rules, {"results": [r], "questions": [q]}, rep=r["rep"])
    print(name, "=>", cc.model.state, cc.status, cc.model.probability)
    assert (cc.model.state, cc.status) == (state, status)
    if name == "noul_ok":  # 用被選項目的機率 0.86，不是 confidence 0.72
        assert cc.model.probability == 0.86


# ---- Form Judge 真的回傳：judge.service.ask_rep＋真的彎舉題庫＋寫好答案的假模型 ----
class _Scripted(JudgeProvider):
    name = "scripted"

    def __init__(self, reply):
        self.reply = reply

    async def ask(self, frames, context, questions):
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply


def _reply(torso: dict | None, arm: float = 0.9) -> ProviderReply:
    answers = {
        "whole_body_in_frame": ProviderAnswer(
            {"in_frame": 0.9, "cut_off": 0.05, "cannot_tell": 0.05}
        ),
        "arm_visible": ProviderAnswer({"true": arm, "false": round(1 - arm, 6)}),
        "upper_arm_swing": ProviderAnswer(
            {"none": 0.9, "slight": 0.05, "large": 0.03, "cannot_tell": 0.02}
        ),
        "top_range": ProviderAnswer({"full": 0.9, "partial": 0.05, "cannot_tell": 0.05}),
    }
    if torso is not None:
        answers["torso_swing"] = ProviderAnswer(torso)
    return ProviderReply(answers=answers, model="test/scripted")


def form_judge(
    tmp_path, reply, view: str = "side", rep: int = 1, visible_min: float = 0.5
) -> list[dict]:
    runs = tmp_path / "judge_runs"
    s = json.loads(JUDGE_SESSION.read_text(encoding="utf-8"))
    for k in s["keyframes"]:
        (runs / k["ref"]).parent.mkdir(parents=True, exist_ok=True)
        (runs / k["ref"]).write_bytes(JPEG)
    for row in s["reps"]:
        row["view"] = view
    (runs / "sessions").mkdir(parents=True, exist_ok=True)
    (runs / "sessions" / f"{s['session_id']}.json").write_text(json.dumps(s), encoding="utf-8")
    settings = JudgeSettings(
        provider="scripted",
        yes_min=0.7,
        no_max=0.3,
        visible_min=visible_min,
        timeout_s=10.0,
        fake_script=None,
        runs_dir=runs,
        exercises_dir=EXERCISES_DIR,
    )
    frames = [f"rep{rep}_{role}" for role in ("bottom", "mid", "top")]
    return anyio.run(
        lambda: judge_service.ask_rep(
            s["session_id"], "bicep_curl", rep, frames, settings=settings, provider=_Scripted(reply)
        )
    )


TORSO = {
    "large": {"none": 0.05, "slight": 0.05, "large": 0.85, "cannot_tell": 0.05},
    "none": {"none": 0.80, "slight": 0.10, "large": 0.05, "cannot_tell": 0.05},  # 12/10 的 0.80
    "slight": {"none": 0.10, "slight": 0.80, "large": 0.05, "cannot_tell": 0.05},
    "between": {"none": 0.45, "slight": 0.10, "large": 0.40, "cannot_tell": 0.05},  # 「有」0.40
    "cannot_tell": {"none": 0.10, "slight": 0.05, "large": 0.05, "cannot_tell": 0.80},
}


@pytest.mark.parametrize(
    "reply, view, want",
    [
        (_reply(TORSO["large"]), "side", ("agree", "supported", None)),
        (_reply(TORSO["none"]), "side", ("disagree", "unsupported", "rule_model_disagree")),
        (_reply(TORSO["slight"]), "side", ("disagree", "unsupported", "rule_model_disagree")),
        (_reply(TORSO["between"]), "side", ("rule_only", "unsupported", "model_uncertain")),
        (_reply(TORSO["cannot_tell"]), "side", ("not_visible", "unobservable", "model_cannot_see")),
        (
            _reply(TORSO["none"], arm=0.3),
            "side",
            ("not_visible", "unobservable", "model_cannot_see"),
        ),
        (_reply(None), "side", ("no_model_result", "supported", None)),  # 缺題 bad_response
        (RuntimeError("boom"), "side", ("no_model_result", "supported", None)),  # provider_error
        (TimeoutError(), "side", ("no_model_result", "supported", None)),  # timeout
        (_reply(TORSO["none"]), "front", ("no_model_result", "supported", None)),  # 正面不問這題
    ],
    ids=[
        "large",
        "none_1210",
        "slight",
        "between",
        "cannot_tell",
        "arm_not_visible",
        "missing_answer",
        "provider_error",
        "timeout",
        "view_not_supported",
    ],
)
def test_real_form_judge_output(reply, view, want, tmp_path, monkeypatch, session, rules):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    results = form_judge(tmp_path, reply, view=view)
    torso = next(r for r in results if r["question_id"] == "torso_swing")
    print("form judge torso_swing =>", json.dumps(torso, ensure_ascii=False))
    assert "status" not in torso and {"kind", "reason"} <= set(torso)  # D3a 的形狀，不是合約範例
    cc = _cc(session, rules, results)
    v = verify_claim(CLAIM_1210, session, rules, judge_results=results)
    print("c8 =>", cc.status, "|", v.verdict, v.check, v.reason_code)
    assert (cc.status, v.verdict) == want[:2]
    assert v.reason_code == want[2] if want[2] else v.check != "cross_model"


def test_unjudgeable_reasons_cover_form_judge_codes():
    codes = {
        judge_models.NOT_VISIBLE,
        judge_models.TIMEOUT,
        judge_models.PROVIDER_ERROR,
        judge_models.BAD_RESPONSE,
        judge_models.VIEW_NOT_SUPPORTED,
    }
    assert set(load_table()["unjudgeable_reasons"]["map"]) == codes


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


# 12/13 Kimmerle 側面彎舉第 4 下上臂晃動的原值：選 none，但 none 只有 0.52；slight 0.34 也算沒有（PM 12/11）
QA_1213_REP4 = {
    "none": 0.522948157360171,
    "slight": 0.3444340868918931,
    "large": 0.11763927575498029,
    "cannot_tell": 0.014978479992955573,
}


def test_no_side_adds_up_every_no_option_like_the_contract(session, rules):
    """ROY-759 P0-2：規則沒旗標、模型「有」0.12（≤ 低門檻 0.3）、「沒有」none＋slight 0.87（≥ 0.7）。

    報告列上的 model.verdict 照合約（單選題看選項加總）是 no，C8 卻只看被選項目 none 0.52，
    寫成模型沒把握 ⇒ 報告同一列「是」的機率 0.12、門檻 0.7／0.3，旁邊卻寫「模型不確定」。
    裁定表把 slight 當成沒有，「沒有」的機率就是兩個沒有的選項加起來：兩邊都說沒有 ⇒ agree。
    """
    set_rule_state(session, "not_flagged")
    cc = _cc(session, rules, bundle(judge(choice="none", probabilities=QA_1213_REP4)))
    assert cc.model.state == "no", cc.detail
    assert (cc.status, cc.reason_code, cc.can_say) == ("agree", None, True)
    assert cc.model.probability == pytest.approx(0.867382, abs=1e-6)  # 「沒有」的選項加總
    assert "P(yes) 0.12" in cc.detail and "threshold 0.70" in cc.detail


@pytest.mark.parametrize(
    ("probs", "want"),
    [
        (QA_1213_REP4, "no"),
        ({"none": 0.40, "slight": 0.15, "large": 0.40, "cannot_tell": 0.05}, "uncertain"),
        # 「有」只有 0.05，但看不出來 0.35 ⇒「沒有」只有 0.60，不能說沒有
        ({"none": 0.50, "slight": 0.10, "large": 0.05, "cannot_tell": 0.35}, "uncertain"),
        ({"none": 0.05, "slight": 0.05, "large": 0.85, "cannot_tell": 0.05}, "yes"),
        ({"none": 0.10, "slight": 0.80, "large": 0.05, "cannot_tell": 0.05}, "no"),
    ],
)
def test_c8_model_state_matches_the_report_row_verdict(probs, want, session, rules):
    """同一下同一題：C8 的模型說法和報告列上的 model.verdict（rep_checks，照合約）要是同一個。"""
    from groundedcoach.verifier.rep_checks import build_rep_checks

    set_rule_state(session, "not_flagged")
    choice = max((k for k in probs if k != "cannot_tell"), key=lambda k: probs[k])
    results = bundle(judge(choice=choice, probabilities=probs))
    assert _cc(session, rules, results).model.state == want
    row = next(
        c
        for rep in build_rep_checks(session, rules, results)
        for c in rep["checks"]
        if c["check_id"] == "r1:trunk_swing"
    )
    assert row["model"]["verdict"] == want
    assert (row["cross_check"]["reason_code"] == "model_uncertain") == (want == "uncertain")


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


# ---- 題目對到規則：預設讀真的題庫（D4 load_standards），可見性題同 Form Judge 的認法 ----
def test_real_curl_bank_is_used_by_default(monkeypatch, session, rules):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    bank = arbitration.question_bank(None, "bicep_curl")
    assert bank.maps["torso_swing"] == "trunk_swing"
    assert bank.visibility == frozenset({"arm_visible"})
    assert _cc(session, rules, [MODEL["no"]]).status == "disagree"  # 不帶題目清單也對得到
    hidden = {**VISIBLE, "choice": "false", "probabilities": {"true": 0.35, "false": 0.65}}
    assert _cc(session, rules, [hidden, MODEL["no"]]).status == "not_visible"


def test_visibility_questions_match_form_judge_for_every_exercise(monkeypatch):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    exercises = list_exercises(EXERCISES_DIR)
    assert {"bicep_curl", "shoulder_press"} <= set(exercises)
    for ex in exercises:
        std = load_standards(ex, EXERCISES_DIR)
        bank = arbitration.question_bank(None, ex)
        want = {q.question_id for q in std.questions if judge_models.is_visibility(q)}
        print(ex, "visibility =>", sorted(bank.visibility))
        assert bank.visibility == want
        inline = {"results": [], "questions": [q.to_dict() for q in std.questions]}
        assert arbitration.question_bank(inline, ex) == bank  # 帶題目清單結果一樣


def test_questions_from_another_exercises_dir(tmp_path, monkeypatch, session, rules):
    shutil.copytree(EXERCISES_DIR / "bicep_curl", tmp_path / "bicep_curl")
    qfile = tmp_path / "bicep_curl" / "questions.json"
    doc = json.loads(qfile.read_text(encoding="utf-8"))
    for q in doc["questions"]:
        if q["id"] == "torso_swing":
            q["maps_to_rule"] = "upper_arm_swing"
    qfile.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))
    assert _cc(session, rules, [MODEL["no"]]).status == "no_model_result"  # 不再對到 trunk_swing


def test_broken_question_bank_fails_loudly(tmp_path, monkeypatch, session, rules):
    shutil.copytree(EXERCISES_DIR / "bicep_curl", tmp_path / "bicep_curl")
    (tmp_path / "bicep_curl" / "questions.json").write_text('{"questions": [{"id": 1}]}')
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))
    with pytest.raises(GCError, match="invalid standards for bicep_curl"):
        _cc(session, rules, [MODEL["no"]])


def test_slight_counts_as_no_problem(session, rules):
    """彎舉題庫：規則觸發 ⇔ 答 large；slight 在規則門檻以下。"""
    r = judge(
        choice="slight",
        probabilities={"none": 0.10, "slight": 0.80, "large": 0.05, "cannot_tell": 0.05},
    )
    cc = _cc(session, rules, bundle(r))
    assert (cc.model.state, cc.status, cc.reason_code) == ("no", "disagree", "rule_model_disagree")


def test_rule_with_two_questions_uses_the_first_that_says_something(session, rules):
    questions = [
        *QUESTIONS,
        {"question_id": "control", "type": "score", "maps_to_rule": "trunk_swing"},
    ]
    score = judge(
        question_id="control",
        type="score",
        choice="partly controlled",
        probabilities={"uncontrolled": 0.1, "partly controlled": 0.8, "fully controlled": 0.1},
    )
    for results in ([score, MODEL["yes"]], [MODEL["yes"], score]):
        cc = _cc(session, rules, {"results": results, "questions": questions})
        assert (cc.model.question_id, cc.status) == ("torso_swing", "agree")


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
    assert _cc(session, rules, bundle(MODEL["no"])).model.state == "no"  # none＋slight 0.90 ≥ 0.9
    probs = {"none": 0.75, "slight": 0.10, "large": 0.10, "cannot_tell": 0.05}
    cc = _cc(session, rules, bundle(judge(probabilities=probs)))  # 「沒有」要 ≥ 0.9，0.85 不夠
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


# ---- 審查第 1 輪 必修 1：兩邊一致時，句子講的方向要和兩邊的說法一樣 ----
def _d3a(choice: str, probs: dict, rep: int = 1) -> list[dict]:
    """Form Judge 形狀：可見性過了、torso_swing 選 choice。"""
    return [
        {
            "rep": rep,
            "question_id": "arm_visible",
            "kind": "visibility",
            "choice": "true",
            "probabilities": {"true": 0.95, "false": 0.05},
            "judgeable": True,
            "reason": None,
        },
        {
            "rep": rep,
            "question_id": "torso_swing",
            "kind": "form",
            "choice": choice,
            "probabilities": probs,
            "judgeable": True,
            "reason": None,
        },
    ]


JUDGE_CLAIM = {"id": "p", "type": "form", "rule_id": "trunk_swing", "joint": "torso"}
STILL = "Your torso stayed still on rep 1."
SWUNG = "Your torso swung on rep 1."


@pytest.mark.parametrize("section", ["did_well", "good"])
def test_good_claim_when_both_sources_say_problem_is_contradicted(
    section, monkeypatch, session, rules
):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    ev = [{"rep": 1, "field": "judge.torso_swing", "value": "large"}]
    claim = {**JUDGE_CLAIM, "text": STILL, "section": section, "evidence": ev}
    v = verify_claim(claim, session, rules, judge_results=_d3a("large", TORSO["large"]))
    print(f"{section} + rule flagged + model large =>", v)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "cross_model",
        "claim_against_sources",
    )
    assert f"section {section}" in v.detail


@pytest.mark.parametrize("section", ["to_fix", "fix"])
def test_fix_claim_when_both_sources_say_no_problem_is_contradicted(
    section, monkeypatch, session, rules
):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    set_rule_state(session, "not_flagged")
    probs = {"none": 0.85, "slight": 0.05, "large": 0.05, "cannot_tell": 0.05}
    ev = [{"rep": 1, "field": "judge.torso_swing", "value": "none"}]
    claim = {**JUDGE_CLAIM, "text": SWUNG, "section": section, "evidence": ev}
    v = verify_claim(claim, session, rules, judge_results=_d3a("none", probs))
    print(f"{section} + rule not flagged + model none =>", v)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "cross_model",
        "claim_against_sources",
    )


def test_claims_that_match_both_sources_still_pass(monkeypatch, session, rules):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    fix = {**JUDGE_CLAIM, "text": SWUNG, "section": "to_fix"}
    fix["evidence"] = [{"rep": 1, "field": "judge.torso_swing", "value": "large"}]
    assert verify_claim(
        fix, session, rules, judge_results=_d3a("large", TORSO["large"])
    ).verdict == ("supported")
    assert verify_claim(CLAIM_1210, session, rules, judge_results=bundle(MODEL["yes"])).verdict == (
        "supported"
    )
    set_rule_state(session, "not_flagged")
    probs = {"none": 0.85, "slight": 0.05, "large": 0.05, "cannot_tell": 0.05}
    good = {**JUDGE_CLAIM, "text": STILL, "section": "did_well"}
    good["evidence"] = [{"rep": 1, "field": "judge.torso_swing", "value": "none"}]
    assert verify_claim(good, session, rules, judge_results=_d3a("none", probs)).verdict == (
        "supported"
    )
    assert verify_claim(CLAIM_OK, session, rules, judge_results=bundle(MODEL["no"])).verdict == (
        "supported"
    )


@pytest.mark.parametrize(
    "section, state",
    [
        ("did_well", "flagged"),
        ("good", "flagged"),
        ("to_fix", "not_flagged"),
        ("fix", "not_flagged"),
    ],
)
def test_rule_only_claim_against_the_rule_is_contradicted(section, state, session, rules):
    """沒有模型結果時只靠規則：句子講反規則的方向也擋（文件「怎麼定案」寫明）。"""
    set_rule_state(session, state)
    ev = [{"rep": 1, "field": "view", "value": "side"}]  # 不引用規則的特徵，C7 不管
    claim = {
        **JUDGE_CLAIM,
        "text": "About your torso on rep 1.",
        "section": section,
        "evidence": ev,
    }
    v = verify_claim(claim, session, rules, judge_results=None)
    print(f"{section} + rule {state} + no model =>", v)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "cross_model",
        "claim_against_sources",
    )


@pytest.mark.parametrize("state", ["flagged", "not_flagged"])
def test_claims_without_section_keep_midterm_behaviour(state, session, rules):
    set_rule_state(session, state)
    ev = [{"rep": 1, "field": "view", "value": "side"}]
    claim = {**JUDGE_CLAIM, "text": "About your torso on rep 1.", "evidence": ev}
    model = MODEL["yes"] if state == "flagged" else MODEL["no"]
    for results in (None, bundle(model)):
        assert verify_claim(claim, session, rules, judge_results=results).verdict == "supported"


def test_claim_against_sources_is_the_worst_across_reps(session, rules):
    """第 1 下講反（兩邊都說有晃，句子說做得好）、第 2 下對不上：先報講反的。"""
    claim = {
        **CLAIM_OK,
        "evidence": [
            {"rep": 1, "field": "view", "value": "side"},
            {"rep": 2, "field": "view", "value": "side"},
        ],
    }
    v = verify_claim(claim, session, rules, judge_results=bundle(MODEL["yes"], judge(rep=2)))
    assert (v.reason_code, v.detail.startswith("rep 1")) == ("claim_against_sources", True)


# ---- 審查第 1 輪 建議 3：沒有模型結果時不讀題庫 ----
def test_no_model_results_do_not_read_the_question_bank(tmp_path, monkeypatch, session, rules):
    shutil.copytree(EXERCISES_DIR / "bicep_curl", tmp_path / "bicep_curl")
    (tmp_path / "bicep_curl" / "questions.json").write_text('{"questions": [{"id": 1}]}')
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))
    for results in (None, [], {"results": []}):
        assert _cc(session, rules, results).status == "no_model_result"
    assert verify_claim(CLAIM_1210, session, rules).verdict == "supported"


# ---- 審查第 1 輪 建議 4：可見性照 Form Judge 自己的門檻（GC_JUDGE_VISIBLE_MIN）----
def test_visibility_follows_the_form_judge_threshold(tmp_path, monkeypatch, session, rules):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    results = form_judge(tmp_path, _reply(TORSO["large"], arm=0.45), visible_min=0.3)
    torso = next(r for r in results if r["question_id"] == "torso_swing")
    arm = next(r for r in results if r["question_id"] == "arm_visible")
    print(
        "arm_visible =>",
        arm["choice"],
        arm["probabilities"],
        "| torso judgeable =>",
        torso["judgeable"],
    )
    assert torso["judgeable"] is True  # Form Judge 照 0.3 判：看得到
    cc = _cc(session, rules, results)
    print("c8 =>", cc.model.state, cc.status)
    assert (cc.model.state, cc.status) == ("yes", "agree")


# ---- 審查第 1 輪 建議 5：題庫裡對到規則的題目，每個選項都要在選項對照表 ----
def test_every_mapped_option_is_in_choice_stance(monkeypatch):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    for ex in list_exercises(EXERCISES_DIR):
        bank = arbitration.question_bank(None, ex)
        for q in load_standards(ex, EXERCISES_DIR).questions:
            if q.maps_to_rule is None:
                continue
            missing = [
                o
                for o in judge_models.options(q)
                if arbitration.stance_for(bank, q.question_id, o) is None
            ]
            assert missing == [], f"{ex}/{q.question_id}: options {missing} not in choice_stance"


# ---- 審查第 1 輪 建議 6：metrics. 的值是清單或物件 ⇒ 一行 contradicted，不丟 TypeError ----
@pytest.mark.parametrize("value", [[118.0], {"v": 118.0}])
def test_c5_metric_value_must_be_scalar(value, metric_session, rules):
    ctx = CheckContext(session=metric_session, rules=rules, judge_results=None)
    r = _c5().run(_ev("metrics.rom_deg", value), ctx)
    print("metrics value", value, "=>", r)
    assert r[0] == "contradicted" and "must be a number, string or null" in r[1]


# ---- 審查第 1 輪 建議 7：C5 不依賴 C8 的模組 ----
def test_c5_reads_judge_results_from_a_neutral_module():
    import groundedcoach.verifier.checks.c5_evidence as c5

    assert c5.find_result.__module__ == "groundedcoach.verifier.judge_results"


def test_rule_only_claim_citing_rule_features_is_left_to_c7(session, claims_1210, rules):
    """只靠規則、句子引用了規則的特徵 ⇒ 方向照 C7（D6b1 定的：7.2 沒過 10，做得好成立）。"""
    c = copy.deepcopy(claims_1210["r1210_trunk_swing"])
    c["section"], c["text"] = "did_well", STILL
    assert verify_claim(c, session, rules).verdict == "supported"
    # 同一句換成不引用規則特徵的 evidence ⇒ C7 沒意見，C8 照規則（第 1 下有旗標）擋
    c["evidence"] = [{"rep": 1, "field": "view", "value": "side"}]
    v = verify_claim(c, session, rules)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "cross_model",
        "claim_against_sources",
    )
    # 有模型結果、兩邊都說有晃 ⇒ 引用了規則特徵也擋（必修 1）
    c["evidence"] = [{"rep": 1, "field": "trunk_swing_deg", "value": 7.2}]
    v = verify_claim(c, session, rules, judge_results=bundle(MODEL["yes"]))
    assert (v.check, v.reason_code) == ("cross_model", "claim_against_sources")


@pytest.fixture
def claims_1210():
    doc = json.loads((REAL / "claims.json").read_text(encoding="utf-8"))
    return {c["id"]: c for c in doc["claims"]}


# ---- 審查第 2 輪 必修 1：划船（bent_over_row）的選項 ----
ROW_OPTIONS = {  # 划船題庫每題的選項（cannot_tell 另加）
    "torso_upright": ["near_parallel", "about_45", "upright"],
    "trunk_swing": ["still", "slight", "swings"],
    "short_pull": ["above_back", "level_with_back", "below_back"],
    "shrug": ["stays_down", "toward_ear"],
}


@pytest.mark.parametrize(
    "qid, choice, state",
    [
        (
            "torso_upright",
            "near_parallel",
            "no",
        ),  # 第一個選項＝沒毛病（docs/standards/bent_over_row.md）
        (
            "torso_upright",
            "about_45",
            "uncertain",
        ),  # 剛好在門檻上（trunk_tilt_median < 45）：待 PM 確認
        ("torso_upright", "upright", "yes"),
        ("trunk_swing", "still", "no"),
        ("trunk_swing", "slight", "no"),  # 和彎舉同一個定法（PM 12/11）：待 PM 確認划船也一樣
        ("trunk_swing", "swings", "yes"),
        ("short_pull", "above_back", "no"),
        (
            "short_pull",
            "level_with_back",
            "uncertain",
        ),  # 剛好在門檻上（max_elbow_lift < 0）：待 PM 確認
        ("short_pull", "below_back", "yes"),
        ("shrug", "stays_down", "no"),
        ("shrug", "toward_ear", "yes"),
    ],
)
def test_bent_over_row_options(qid, choice, state, monkeypatch):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    bank = arbitration.question_bank(None, "bent_over_row")
    assert bank.maps[qid] == qid  # 划船每題對到同名規則
    r = {"rep": 1, "question_id": qid, "kind": "form", "choice": choice}
    # Form Judge 每個選項都有機率（沒回的補 0）：被選的 0.9，其他選項分掉 0.1
    others = [o for o in ROW_OPTIONS[qid] if o != choice] + ["cannot_tell"]
    r["probabilities"] = {o: round(0.1 / len(others), 6) for o in others} | {choice: 0.9}
    r["judgeable"], r["reason"] = True, None
    m = arbitration.model_side(1, qid, [r], bank, load_xcheck_settings())
    print(qid, choice, "=>", m.state, m.note)
    assert m.state == state


# ---- 審查第 2 輪 建議 1：只靠規則時，交給 C7 的只有引用了規則特徵的那幾下 ----
def test_rule_only_direction_is_left_to_c7_per_rep(session, rules):
    session["reps"][1]["trunk_swing_deg"] = 15.0  # 第 2 下有旗標，而且過門檻
    only_rep2 = {
        **JUDGE_CLAIM,
        "text": STILL,
        "section": "did_well",
        "evidence": [{"rep": 2, "field": "view", "value": "side"}],
    }
    v = verify_claim(only_rep2, session, rules)
    assert (v.verdict, v.reason_code) == ("contradicted", "claim_against_sources")
    # 多引用第 1 下沒過門檻的 7.2：C7 只看第 1 下，第 2 下的方向還是要 C8 看
    both = {
        **only_rep2,
        "evidence": [{"rep": 1, "field": "trunk_swing_deg", "value": 7.2}, *only_rep2["evidence"]],
    }
    v = verify_claim(both, session, rules)
    print("rep1 7.2 + rep2 view =>", v)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "cross_model",
        "claim_against_sources",
    )
    assert v.detail.startswith("rep 2")


# ---- 高腳杯深蹲（main 在第 2 輪審查後加的）：同一個代號在不同題意思相反，要按題對照 ----
@pytest.mark.parametrize(
    "qid, choice, state",
    [
        (
            "depth_shallow",
            "below_knee",
            "no",
        ),  # 第一個選項＝沒毛病（docs/standards/goblet_squat.md）
        ("depth_shallow", "level_with_knee", "no"),  # 大腿約平行，15 度門檻以內：待 PM 確認
        ("depth_shallow", "above_knee", "yes"),
        ("trunk_lean", "upright", "no"),
        ("trunk_lean", "moderate", "no"),  # 前傾但胸口朝前，45 度門檻以下：待 PM 確認
        ("trunk_lean", "excessive", "yes"),
        ("hip_rise_first", "together", "no"),
        ("hip_rise_first", "hips_first", "yes"),
    ],
)
def test_goblet_squat_options(qid, choice, state, monkeypatch):
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    bank = arbitration.question_bank(None, "goblet_squat")
    assert bank.maps[qid] == qid
    assert arbitration.stance_for(bank, qid, choice) == state


def test_same_option_code_can_mean_opposite_things(monkeypatch):
    """upright：划船 torso_upright 是毛病（有），高腳杯深蹲 trunk_lean 是沒毛病（沒有）。"""
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    row = arbitration.question_bank(None, "bent_over_row")
    squat = arbitration.question_bank(None, "goblet_squat")
    assert arbitration.stance_for(row, "torso_upright", "upright") == "yes"
    assert arbitration.stance_for(squat, "trunk_lean", "upright") == "no"
    # 帶題目清單（inline）時也一樣按動作查
    inline = {
        "results": [],
        "questions": [{"id": "trunk_lean", "type": "choice", "maps_to_rule": "trunk_lean"}],
    }
    bank = arbitration.question_bank(inline, "goblet_squat")
    assert arbitration.stance_for(bank, "trunk_lean", "upright") == "no"
