"""D6b1 步驟 2：12/10 抓到的兩個真實錯誤（門檻一致 C7、退件原因不是規則 C4）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.verifier.checks import CheckContext, form_check, list_checks
from groundedcoach.verifier.outcome import REASON_CODES, ClaimStatus, to_status
from groundedcoach.verifier.rules_verifier import run_checks, verify_claim, verify_claims

REAL = Path(__file__).parent.parent / "fixtures" / "verifier" / "real_1210"
REJECT_REASONS = (
    "low_confidence",
    "paused",
    "partial_range",
    "too_fast",
    "too_slow",
    "outside_set",
)


@pytest.fixture
def session():
    return json.loads((REAL / "session.json").read_text(encoding="utf-8"))


@pytest.fixture
def claims():
    out = json.loads((REAL / "claims.json").read_text(encoding="utf-8"))
    return {c["id"]: c for c in out["claims"]}


@pytest.fixture(scope="module")
def rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


def _threshold_check():
    return next(c for c in list_checks() if c.id == "threshold")


# ---- 測試資料本身 ----
def test_fixture_is_the_1210_case(session, rules):
    reps = session["reps"]
    assert session["summary"]["reps_counted"] == len(reps) == 6
    assert all(r["flags"] == ["trunk_swing"] for r in reps)
    swing = [r["trunk_swing_deg"] for r in reps]
    assert (min(swing), max(swing)) == (6.8, 8.0)
    th = form_check(rules, "trunk_swing")["value"]
    assert all(v < th for v in swing)  # 沒有一下真的過 10 度
    assert reps[0]["shoulder_shift_norm"] == 0.12


def test_fixture_has_no_source_file_name():
    assert json.loads((REAL / "session.json").read_text(encoding="utf-8"))["source"][
        "path_or_url"
    ].startswith("fixture:")
    for p in REAL.iterdir():
        text = p.read_text(encoding="utf-8").lower()
        for ext in (".mp4", ".mov", ".webm", ".avi"):
            assert ext not in text, f"{p.name} mentions {ext}"


# ---- 7. 門檻一致：旗標有身體晃動，但數字沒過門檻 ----
def test_flag_below_threshold_is_contradicted(session, claims, rules):
    v = verify_claim(claims["r1210_trunk_swing"], session, rules)
    print(v)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "threshold",
        "evidence_below_threshold",
    )
    assert "7.2" in v.detail and "> 10" in v.detail
    assert to_status(v) == ClaimStatus("needs_action", "evidence_below_threshold")


# ---- 8. 真的過門檻的不誤擋 ----
def test_real_trigger_condition_is_supported(session, claims, rules):
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["evidence"] = [{"rep": 1, "field": "shoulder_shift_norm", "value": 0.12}]
    v = verify_claim(c, session, rules)
    print(v)
    assert (v.verdict, v.check) == ("supported", "all")
    assert to_status(v) == ClaimStatus("verified", None)


def test_one_crossing_value_is_enough(session, claims, rules):
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["evidence"].append({"rep": 1, "field": "shoulder_shift_norm", "value": 0.12})
    assert verify_claim(c, session, rules).verdict == "supported"


def test_extra_row_field_still_compared_with_table(session, claims, rules):
    # C5 認數據列實際帶的欄位，但值照樣要對得上
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["evidence"] = [{"rep": 1, "field": "shoulder_shift_norm", "value": 0.30}]
    v = verify_claim(c, session, rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    # 數據列沒有的欄位仍是 unknown field
    c["evidence"] = [{"rep": 1, "field": "elbow_hip_dx_norm_max", "value": 0.5}]
    v = verify_claim(c, session, rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert "unknown field" in v.detail


def test_good_section_is_inverted(session, claims, rules):
    # 「做得好的」那一段：不能有任何一個值滿足觸發條件
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["section"] = "good"
    c["text"] = "Your torso stayed still on rep 1."
    assert verify_claim(c, session, rules).verdict == "supported"  # 7.2 沒過 10
    c["evidence"].append({"rep": 1, "field": "shoulder_shift_norm", "value": 0.12})
    v = verify_claim(c, session, rules)
    print(v)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "threshold",
        "evidence_crosses_threshold",
    )
    assert "0.12" in v.detail


def test_no_rule_feature_in_evidence_is_left_to_c5(session, claims, rules):
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["evidence"] = [{"rep": 1, "field": "flags", "value": "trunk_swing"}]
    assert verify_claim(c, session, rules).verdict == "supported"
    c["evidence"] = []
    v = verify_claim(c, session, rules)
    assert (v.verdict, v.check) == ("unsupported", "evidence")


def test_threshold_check_less_than_op(session, rules):
    # tempo 類、op 是 "<"（eccentric_fast：下放秒數 < 0.8）
    run = _threshold_check().run
    claim = {"id": "t", "type": "tempo", "section": "fix", "rule_id": "eccentric_fast", "text": ""}
    ctx = CheckContext(session=session, rules=rules)
    claim["evidence"] = [{"rep": 1, "field": "eccentric_sec", "value": 1.2}]
    session["reps"][0]["eccentric_sec"] = 1.2  # C7 看表上的值
    r = run(claim, ctx)
    assert r is not None and r[0] == "contradicted" and r[2] == "evidence_below_threshold"
    assert "< 0.8" in r[1]
    session["reps"][0]["eccentric_sec"] = 0.5
    claim["evidence"] = [{"rep": 1, "field": "eccentric_sec", "value": 0.5}]
    assert run(claim, ctx) is None


def test_no_section_uses_flags_to_tell_direction(session, claims, rules):
    # 期中格式沒有 section：被引用的那一下帶這條規則的旗標 ⇒ 當成 fix 查
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    del c["section"]
    v = verify_claim(c, session, rules)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "threshold",
        "evidence_below_threshold",
    )
    # 那一下沒有這條規則的旗標 ⇒ 分不出在講要改的還是做得好的，C7 沒意見
    session["reps"][0]["flags"] = []
    assert verify_claim(c, session, rules).verdict == "supported"


def test_threshold_check_placement_and_scope():
    checks = list_checks()
    ids = [c.id for c in checks]
    assert ids[:7] == [
        "count",
        "unobservable_topic",
        "view",
        "rule_exists",
        "evidence",
        "praise",
        "threshold",
    ]
    th = _threshold_check()
    assert th.num == 7
    assert th.applies_to == frozenset({"form", "tempo"})


def test_threshold_ignores_claims_without_rule(session, rules):
    run = _threshold_check().run
    ctx = CheckContext(session=session, rules=rules)
    ev = [{"rep": 1, "field": "trunk_swing_deg", "value": 7.2}]
    assert run({"type": "form", "rule_id": None, "evidence": ev}, ctx) is None
    assert run({"type": "form", "rule_id": "made_up", "evidence": ev}, ctx) is None


# ---- 9. 退件原因不是規則 ----
@pytest.mark.parametrize("reason", REJECT_REASONS)
def test_reject_reason_as_rule(reason, session, claims, rules):
    c = copy.deepcopy(claims["r1210_low_confidence"])
    c["rule_id"] = reason
    v = verify_claim(c, session, rules)
    print(v)
    assert (v.verdict, v.check, v.reason_code) == (
        "unsupported",
        "rule_exists",
        "reject_reason_as_rule",
    )
    assert reason in v.detail and "reject reason" in v.detail
    assert to_status(v) == ClaimStatus("needs_action", "reject_reason_as_rule")


def test_invented_rule_keeps_generic_code(session, claims, rules):
    c = copy.deepcopy(claims["r1210_low_confidence"])
    c["rule_id"] = "elbow_bend_30deg"
    v = verify_claim(c, session, rules)
    # 查核項沒給細代碼時，ClaimVerdict 直接帶「查核項名_裁定」，和 to_status 一致（r1 建議 1）
    assert (v.verdict, v.check, v.reason_code) == (
        "unsupported",
        "rule_exists",
        "rule_exists_unsupported",
    )
    assert to_status(v) == ClaimStatus("needs_action", "rule_exists_unsupported")


def test_new_reason_codes_are_listed():
    for code in ("evidence_below_threshold", "evidence_crosses_threshold", "reject_reason_as_rule"):
        assert code in REASON_CODES


def test_both_real_claims_together(session, rules):
    out = json.loads((REAL / "claims.json").read_text(encoding="utf-8"))
    got = [
        (v.claim_id, v.verdict, v.check, v.reason_code) for v in verify_claims(out, session, rules)
    ]
    assert got == [
        ("r1210_trunk_swing", "contradicted", "threshold", "evidence_below_threshold"),
        ("r1210_low_confidence", "unsupported", "rule_exists", "reject_reason_as_rule"),
    ]


# ---- review r1 必修 1：C7 用表上的值判門檻，不用句子寫的值 ----
def test_threshold_uses_table_value_not_claimed_value(session, claims, rules):
    # 表上 7.2 度；句子寫 10.5，在 C5 的 ±5 度內，會先過 C5
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["evidence"] = [{"rep": 1, "field": "trunk_swing_deg", "value": 10.5}]
    v = verify_claim(c, session, rules)
    print(v)
    assert (v.verdict, v.check, v.reason_code) == (
        "contradicted",
        "threshold",
        "evidence_below_threshold",
    )
    assert "10.5" in v.detail and "7.2" in v.detail


# ---- review r1 必修 2：section 認 C1 合約的 to_fix／did_well ----
@pytest.mark.parametrize("good", ["did_well", "good"])
def test_did_well_section_is_inverted(good, session, claims, rules):
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["section"] = good
    c["text"] = "Your torso stayed still on rep 1."
    v = verify_claim(c, session, rules)
    print(v)
    assert v.verdict == "supported"  # 7.2 沒過 10，做得好成立
    c["evidence"].append({"rep": 1, "field": "shoulder_shift_norm", "value": 0.12})
    v = verify_claim(c, session, rules)
    assert (v.check, v.reason_code) == ("threshold", "evidence_crosses_threshold")


@pytest.mark.parametrize("fix", ["to_fix", "fix"])
def test_to_fix_section_must_cross(fix, session, claims, rules):
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["section"] = fix
    session["reps"][0]["flags"] = []  # 不靠旗標推方向，section 自己就要生效
    v = verify_claim(c, session, rules)
    assert (v.check, v.reason_code) == ("threshold", "evidence_below_threshold")


# ---- review r1 必修 3：數據列的額外欄位不是純量時，不認、不當掉 ----
@pytest.mark.parametrize(
    ("field", "table", "said"),
    [
        ("metrics", {"shoulder_shift_norm": 0.12}, {"shoulder_shift_norm": 0.12}),
        ("metrics", {"shoulder_shift_norm": 0.12}, 0.12),
        ("series", [[0.1, 1.2], [0.2, 1.3]], 1.2),
        ("rule_checks", [{"rule_id": "trunk_swing", "value": 0.12}], 0.12),
    ],
)
def test_non_scalar_extra_field_is_unknown(field, table, said, session, claims, rules):
    session["reps"][0][field] = table
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["evidence"] = [{"rep": 1, "field": field, "value": said}]
    v = verify_claim(c, session, rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert "unknown field" in v.detail


# ---- review r2 必修 1：evidence 的 field 不是字串、rep 不能當鍵時，不當掉 ----
@pytest.mark.parametrize(
    "ev",
    [
        {"rep": 1, "field": ["x"], "value": 1},
        {"rep": 1, "field": {"a": 1}, "value": 1},
        {"rep": [1], "field": "shoulder_shift_norm", "value": 0.12},
    ],
    ids=["field-list", "field-dict", "rep-list"],
)
def test_unhashable_evidence_is_unknown_field(ev, session, claims, rules):
    c = copy.deepcopy(claims["r1210_trunk_swing"])
    c["evidence"] = [ev]
    v = verify_claim(c, session, rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert "unknown field" in v.detail


@pytest.mark.parametrize("field", [["trunk_swing_deg"], {"a": 1}], ids=["list", "dict"])
def test_threshold_ignores_non_string_field(field, session, rules):
    # 正常流程 C5 先擋；C7 單獨跑也不當掉，當成 evidence 裡沒有這條規則的特徵
    claim = {"type": "form", "section": "to_fix", "rule_id": "trunk_swing"}
    claim["evidence"] = [{"rep": 1, "field": field, "value": 1}]
    ctx = CheckContext(session=session, rules=rules)
    assert _threshold_check().run(claim, ctx) is None


# ---- 驗收 7 的「先紅」留在測試裡：拿掉 C7 就判 supported ----
def test_without_threshold_check_it_was_supported(session, claims, rules):
    checks = [c for c in list_checks() if c.id != "threshold"]
    v = run_checks(claims["r1210_trunk_swing"], CheckContext(session=session, rules=rules), checks)
    assert (v.verdict, v.check) == ("supported", "all")
