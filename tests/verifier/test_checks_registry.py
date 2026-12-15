"""D6b1 步驟 1：查核項一條一個檔；順序、定案規則、外層狀態對照表。"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import list_exercises, load_exercise
from groundedcoach.errors import GCError
from groundedcoach.verifier.checks import CHECKS_DIR, CheckContext, list_checks, load_checks
from groundedcoach.verifier.checks.c2_unobservable import UNOBSERVABLE_KEYWORDS
from groundedcoach.verifier.checks.c2_unobservable import run as c2_run
from groundedcoach.verifier.outcome import (
    REASON_CODES,
    STATUS_OF_VERDICT,
    ClaimStatus,
    to_status,
)
from groundedcoach.verifier.rules_verifier import (
    CHECKS,
    ClaimVerdict,
    run_checks,
    verify_claim,
)

FIX = Path(__file__).parent.parent / "fixtures"

# 期中 rules_verifier.py:160-190 寫死的順序；拆檔後必須一樣。
MIDTERM_ORDER = [
    (1, "count"),
    (2, "unobservable_topic"),
    (3, "view"),
    (4, "rule_exists"),
    (5, "evidence"),
    (6, "praise"),
]


@pytest.fixture
def curl_session():
    return json.loads((FIX / "session_sample.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def curl_rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


def _claim(**kw) -> dict:
    base = {"id": "t", "text": "", "type": "form", "evidence": [], "rule_id": None, "joint": None}
    base.update(kw)
    return base


def _write(d: Path, name: str, body: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return p


DUMMY = """
    ID = "dummy"
    APPLIES_TO = None

    def run(claim, ctx):
        return "unsupported", "dummy always says unsupported"
"""


# ---- 1. 拆完的順序和期中一樣 ----
def test_builtin_order_matches_midterm():
    got = [(c.num, c.id) for c in list_checks()]
    assert got[: len(MIDTERM_ORDER)] == MIDTERM_ORDER
    nums = [n for n, _ in got]
    assert nums == sorted(nums)
    assert CHECKS == list_checks()


def test_applies_to_matches_midterm():
    by_id = {c.id: c.applies_to for c in list_checks()}
    assert by_id["count"] == frozenset({"count"})
    assert by_id["rule_exists"] == frozenset({"form", "safety"})
    assert by_id["praise"] == frozenset({"encouragement"})
    for cid in ("unobservable_topic", "view", "evidence"):
        assert by_id[cid] is None


# ---- 2. 加查核項只加檔 ----
def test_extra_check_file_appends_last(tmp_path, curl_session, curl_rules):
    _write(tmp_path, "c9_dummy.py", DUMMY)
    base = list_checks()
    more = list_checks(extra_dirs=[tmp_path])
    assert len(more) == len(base) + 1
    assert (more[-1].num, more[-1].id) == (9, "dummy")
    assert [c.id for c in more[:-1]] == [c.id for c in base]
    # 內建清單沒被汙染
    assert list_checks() == base

    ok = _claim(evidence=[{"rep": 1, "field": "min_elbow", "value": 52}])
    ctx = CheckContext(session=curl_session, rules=curl_rules)
    assert run_checks(ok, ctx, base).verdict == "supported"
    ctx = CheckContext(session=curl_session, rules=curl_rules)
    v = run_checks(ok, ctx, more)
    assert (v.verdict, v.check) == ("unsupported", "dummy")


def test_number_order_is_numeric_not_lexical(tmp_path):
    _write(tmp_path, "c10_late.py", DUMMY.replace('"dummy"', '"late"'))
    _write(tmp_path, "c9_dummy.py", DUMMY)
    ids = [c.id for c in list_checks(extra_dirs=[tmp_path])]
    assert ids[-2:] == ["dummy", "late"]


def test_files_without_number_are_ignored(tmp_path):
    _write(tmp_path, "helpers.py", "X = 1\n")
    _write(tmp_path, "cx_bad.py", DUMMY)
    assert list_checks(extra_dirs=[tmp_path]) == list_checks()


# ---- 3. 順序與定案規則：第一個不是 supported 的就定案 ----
def test_first_non_supported_wins_c2_over_c5(curl_session, curl_rules):
    # 同時違反 C2（手腕看不到）與 C5（min_elbow 說 99，表上 52）
    c = _claim(
        text="Keep your wrist neutral", evidence=[{"rep": 1, "field": "min_elbow", "value": 99}]
    )
    v = verify_claim(c, curl_session, curl_rules)
    assert (v.verdict, v.check) == ("unobservable", "unobservable_topic")
    # 拿掉 C2 的觸發字，同一句就落到 C5
    c["text"] = "Keep your elbow tucked"
    v = verify_claim(c, curl_session, curl_rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")


def test_supported_does_not_stop_the_chain(tmp_path, curl_session, curl_rules):
    # C1 回 supported 不定案；後面的 dummy 照樣跑
    _write(tmp_path, "c9_dummy.py", DUMMY)
    ctx = CheckContext(session=curl_session, rules=curl_rules)
    v = run_checks(_claim(type="count", text="2 reps"), ctx, list_checks(extra_dirs=[tmp_path]))
    assert (v.verdict, v.check) == ("unsupported", "dummy")
    assert ctx.count_grounded is True


def test_count_grounded_lives_on_context(curl_session, curl_rules):
    # C1 對過 summary 的 count 句，C5 不再要求 evidence（期中 rules_verifier.py:155,166,183）
    ctx = CheckContext(session=curl_session, rules=curl_rules)
    v = run_checks(_claim(type="count", text="You did 2 reps"), ctx, list_checks())
    assert (v.verdict, v.check) == ("supported", "all")
    assert ctx.count_grounded is True


def test_supported_detail_unchanged(curl_session, curl_rules):
    c = _claim(evidence=[{"rep": 1, "field": "min_elbow", "value": 52}])
    v = verify_claim(c, curl_session, curl_rules)
    assert v.detail == f"passed C1-C{list_checks()[-1].num}"


# ---- 4. 三個已知會被擋的輸入仍被擋 ----
def test_known_blocked_inputs(curl_session, curl_rules):
    invented = _claim(
        rule_id="elbow_bend_30deg", evidence=[{"rep": 1, "field": "min_elbow", "value": 52}]
    )
    praise = _claim(type="encouragement", text="Perfect form on every rep!")
    wrong_count = _claim(type="count", text="You did 5 reps")
    got = [verify_claim(c, curl_session, curl_rules) for c in (invented, praise, wrong_count)]
    for v in got:
        print(v)
    assert [(v.verdict, v.check) for v in got] == [
        ("unsupported", "rule_exists"),
        ("contradicted", "praise"),
        ("contradicted", "count"),
    ]


def test_verify_claim_takes_judge_results(tmp_path, curl_session, curl_rules):
    _write(
        tmp_path,
        "c9_judge.py",
        """
        ID = "judge_echo"
        APPLIES_TO = None

        def run(claim, ctx):
            return "unsupported", f"judge={ctx.judge_results!r}"
        """,
    )
    c = _claim(evidence=[{"rep": 1, "field": "min_elbow", "value": 52}])
    plain = verify_claim(c, curl_session, curl_rules)
    with_judge = verify_claim(c, curl_session, curl_rules, judge_results={"q1": 0.9})
    assert plain == with_judge  # 內建查核項都不看 judge_results
    ctx = CheckContext(session=curl_session, rules=curl_rules, judge_results={"q1": 0.9})
    v = run_checks(c, ctx, list_checks(extra_dirs=[tmp_path]))
    assert v.detail == "judge={'q1': 0.9}"


def test_check_can_give_reason_code(tmp_path, curl_session, curl_rules):
    _write(
        tmp_path,
        "c9_coded.py",
        """
        ID = "coded"
        APPLIES_TO = ["form"]

        def run(claim, ctx):
            return "contradicted", "why", "special_code"
        """,
    )
    checks = list_checks(extra_dirs=[tmp_path])
    c = _claim(evidence=[{"rep": 1, "field": "min_elbow", "value": 52}])
    v = run_checks(c, CheckContext(session=curl_session, rules=curl_rules), checks)
    assert (v.check, v.reason_code) == ("coded", "special_code")
    assert to_status(v) == ClaimStatus("needs_action", "special_code")
    # APPLIES_TO 不含 safety ⇒ 不跑
    s = _claim(type="safety", text="Stop if it hurts")
    v = run_checks(s, CheckContext(session=curl_session, rules=curl_rules), checks)
    assert v.verdict == "supported"


# ---- 5. 外層狀態對照表 ----
@pytest.mark.parametrize(
    ("verdict", "status"),
    [
        ("supported", "verified"),
        ("contradicted", "needs_action"),
        ("unsupported", "needs_action"),
        ("unobservable", "needs_action"),
    ],
)
def test_status_table(verdict, status):
    assert STATUS_OF_VERDICT[verdict] == status
    v = ClaimVerdict("x", verdict, "count", "")
    s = to_status(v)
    assert s.status == status
    assert s.reason_code == (None if status == "verified" else f"count_{verdict}")


@pytest.mark.parametrize(
    ("check", "verdict", "code"),
    [
        ("count", "contradicted", "count_contradicted"),
        ("unobservable_topic", "unobservable", "unobservable_topic_unobservable"),
        ("view", "unobservable", "view_unobservable"),
        ("rule_exists", "unsupported", "rule_exists_unsupported"),
        ("evidence", "contradicted", "evidence_contradicted"),
        ("evidence", "unsupported", "evidence_unsupported"),
        ("praise", "contradicted", "praise_contradicted"),
    ],
)
def test_reason_code_table(check, verdict, code):
    s = to_status(ClaimVerdict("x", verdict, check, ""))
    assert s == ClaimStatus("needs_action", code)
    assert code in REASON_CODES


def test_midterm_fixture_outputs_all_have_known_codes(curl_session, curl_rules):
    out = json.loads((FIX / "verifier" / "coach_output_curl.json").read_text(encoding="utf-8"))
    for c in out["claims"]:
        s = to_status(verify_claim(c, curl_session, curl_rules))
        assert s.reason_code is None or s.reason_code in REASON_CODES


def test_unknown_verdict_raises():
    with pytest.raises(GCError):
        to_status(ClaimVerdict("x", "maybe", "count", ""))  # type: ignore[arg-type]


# ---- 6. 載入時就擋：編號重複、缺名稱、ID 重複 ----
def test_duplicate_number_fails_at_load(tmp_path):
    _write(tmp_path, "c5_a.py", DUMMY.replace('"dummy"', '"a"'))
    _write(tmp_path, "c5_b.py", DUMMY.replace('"dummy"', '"b"'))
    with pytest.raises(GCError) as ei:
        load_checks([tmp_path])
    assert "c5" in str(ei.value)
    assert "c5_a.py" in str(ei.value) and "c5_b.py" in str(ei.value)
    with pytest.raises(GCError):
        list_checks(extra_dirs=[tmp_path])


def test_number_clash_with_builtin_fails(tmp_path):
    _write(tmp_path, "c5_mine.py", DUMMY)
    with pytest.raises(GCError) as ei:
        list_checks(extra_dirs=[tmp_path])
    assert "c5_evidence.py" in str(ei.value) and "c5_mine.py" in str(ei.value)


def test_missing_names_fail_at_load(tmp_path):
    _write(tmp_path, "c9_half.py", 'ID = "half"\n')
    with pytest.raises(GCError) as ei:
        load_checks([tmp_path])
    assert "APPLIES_TO" in str(ei.value) and "run" in str(ei.value)


def test_duplicate_id_fails_at_load(tmp_path):
    _write(tmp_path, "c9_x.py", DUMMY.replace('"dummy"', '"count"'))
    with pytest.raises(GCError) as ei:
        list_checks(extra_dirs=[tmp_path])
    assert "count" in str(ei.value)


def test_applies_to_must_be_list_not_str(tmp_path):
    _write(tmp_path, "c9_x.py", DUMMY.replace("APPLIES_TO = None", 'APPLIES_TO = "form"'))
    with pytest.raises(GCError):
        load_checks([tmp_path])


def test_builtin_dir_is_the_checks_package():
    assert {c.path.parent for c in list_checks()} == {CHECKS_DIR}


# ---- C2 讀規則檔的選填 unobservable_keywords ----
def test_c2_reads_rule_file_keywords(curl_session):
    rules = SimpleNamespace(
        exercise="goblet_squat",
        form_checks=[],
        unobservable=["elbow_knee_contact"],
        unobservable_keywords={"elbow_knee_contact": ["elbows inside", "手肘碰膝"]},
    )
    v = verify_claim(_claim(text="手肘碰膝蓋了"), curl_session, rules)
    assert (v.verdict, v.check) == ("unobservable", "unobservable_topic")
    # 沒帶這欄：退回代號本身的字
    rules.unobservable_keywords = None
    v = verify_claim(_claim(text="elbow knee contact"), curl_session, rules)
    assert v.check == "unobservable_topic"


# ---- C2 關鍵字表：手肘外張（扶牆挺身）、弓箭步的看不到項目（ROY-785 PR3） ----
ELBOW_FLARE_TALK = (
    "手肘不要外張，貼近身體",
    "手肘往外開了",
    "Keep your elbows tucked; don't let them flare out",
)


def _c2(exercise: str, rule_id: str, text: str):
    rules = load_exercise(exercise, EXERCISES_DIR)
    return c2_run({"type": "form", "rule_id": rule_id, "text": text}, CheckContext({}, rules))


@pytest.mark.parametrize("said", ELBOW_FLARE_TALK)
def test_c2_blocks_elbow_flare_talk_for_wall_push_up(said):
    """扶牆挺身的 unobservable 有 elbow_flare_from_side（側拍看不出手肘外張）：中英文講手肘外張都要擋。"""
    hit = _c2("wall_push_up", "shallow_bend", said)
    assert hit is not None and hit[0] == "unobservable" and "elbow_flare_from_side" in hit[1], said


@pytest.mark.parametrize(
    "said", (*ELBOW_FLARE_TALK, "手肘夾緊，不要往外飄", "Keep your elbows tucked in")
)
def test_c2_does_not_block_elbow_flare_on_the_curl(said):
    """彎舉的 elbow_flare 是判得到的規則（正面拍），unobservable 沒有 elbow_flare_from_side：同樣的句子不擋。"""
    assert _c2("bicep_curl", "elbow_flare", said) is None, said


def test_c2_elbow_flare_keywords_only_apply_where_it_is_unobservable():
    """手肘外張的句子只在 unobservable 有 elbow_flare_from_side 的動作被擋，其他動作都不擋。"""
    for name in list_exercises(EXERCISES_DIR):
        rules = load_exercise(name, EXERCISES_DIR)
        blocks = "elbow_flare_from_side" in rules.unobservable
        rule_id = rules.form_checks[0]["id"]
        for said in ELBOW_FLARE_TALK:
            assert (_c2(name, rule_id, said) is not None) == blocks, (name, said)


@pytest.mark.parametrize("exercise", ["lunge", "wall_push_up", "bent_over_row"])
def test_c2_keywords_cover_unobservable_in_both_languages(exercise):
    """這次動到的動作：unobservable 每個代號在關鍵字表都有英文和中文關鍵字（不再退回英文片語）。

    knee_valgus_from_side 例外：故意不給（表上的註解，AC-36）。深蹲有正面判的 knee_valgus，
    給了關鍵字會把正面拍時講膝內夾的句子也擋掉。
    """
    for code in load_exercise(exercise, EXERCISES_DIR).unobservable:
        assert code in UNOBSERVABLE_KEYWORDS, code
        kws = UNOBSERVABLE_KEYWORDS[code]
        if code == "knee_valgus_from_side":
            assert kws == []
            continue
        assert any(k.isascii() for k in kws) and any(not k.isascii() for k in kws), code


@pytest.mark.parametrize("exercise", list_exercises(EXERCISES_DIR))
def test_rule_messages_avoid_their_own_unobservable_keywords(exercise):
    """每個動作：自己規則的提示句（中英文）不能被自己的 C2 擋掉。

    ROY-785 PR5a 擴到全部動作：徒手深蹲 knee_valgus 原本寫「膝蓋對準腳尖」／"in line with your toes"，
    撞到自己 unobservable 的 toe_alignment（腳尖、toes），正確的提醒句被當成講看不到的項目。
    """
    for fc in load_exercise(exercise, EXERCISES_DIR).form_checks:
        for text in fc["message"].values():
            assert _c2(exercise, fc["id"], text) is None, (fc["id"], text)


# ---- C2：弓箭步講膝內夾（ROY-785 PR5a）：關鍵字放在弓箭步自己的規則檔 ----
KNEE_VALGUS_TALK = (
    "膝蓋不要往內夾",
    "前膝內夾了，往外推一點",
    "蹲下時膝蓋內扣",
    "Don't let your knees cave in",
    "Your front knee is caving in",
    "Watch for knee valgus",
    # ROY-785 PR5b-1：審查實測改前擋不到的說法
    "膝蓋不要往內倒",
    "膝蓋往內",
    "Don't let your knees fall in",
    "Knees drifting inward",
    "Your knee collapsed",
    # 同一批補的變化
    "前膝往內偏了",
    "Your front knee is falling inward",
    "Knees are collapsing as you lower",
)

# 弓箭步能講的正確句子：不能被膝內夾的關鍵字誤擋（ROY-785 PR5b-1）。第 5 句起說明取捨：
# 不放單獨的「往內」（擋到「肚臍往內收」）、單獨的 collapse（擋到講上身的 chest collapse）、drift（擋到 drift forward）。
# 第 1 輪審查：英文 in 會吃到 in front of／in line（前膝太前、髖對齊），knee collapse 原形、-ing 會吃到後膝控制下放，
# 所以 drift 只留 inward，fall in 只留複數 knees 開頭，單數 knee collapse 只留描述毛病的 collapses／collapsed／is collapsing。
CORRECT_LUNGE_CUES = (
    "前膝對準腳踝上方",
    "後膝往地板慢慢放",
    "大腿內側用力夾緊",
    "Keep your front knee over your ankle",
    "肚臍往內收、核心收緊",
    "Don't let your chest collapse forward",
    "Don't let your torso drift forward",
    "Your front knee drifts in front of your ankle; keep your shin more upright",
    "Your front knee is drifting in front of your foot as you lower",
    "Your front knee falls in front of your ankle",
    "Don't let your back knee collapse onto the floor; lower with control",
    "Avoid your back knee collapsing onto the floor",
    "Let your hips fall in line with your shoulders as you lower",
)


@pytest.mark.parametrize("said", KNEE_VALGUS_TALK)
def test_c2_blocks_knee_valgus_talk_for_the_lunge(said):
    """弓箭步只側拍，看不出膝內夾（knee_valgus_from_side）：中英文講膝內夾都要擋。"""
    hit = _c2("lunge", "lunge_depth", said)
    assert hit is not None and hit[0] == "unobservable", said
    assert "knee_valgus_from_side" in hit[1], (said, hit)


@pytest.mark.parametrize("said", CORRECT_LUNGE_CUES)
def test_c2_does_not_block_correct_lunge_cues(said):
    """弓箭步講前膝位置、後膝往下、核心、上身的正確句子，C2 不能擋（關鍵字不能太短，ROY-785 PR5b-1）。"""
    assert _c2("lunge", "lunge_depth", said) is None, said


def test_c2_knee_valgus_keywords_are_the_lunges_own():
    """關鍵字在弓箭步的 rules.json（unobservable_keywords），中英文都有；全域表照舊不給（AC-36）。
    深蹲正面拍判得到膝內夾（knee_valgus），其他動作也一樣：講膝內夾的句子都不擋。"""
    assert UNOBSERVABLE_KEYWORDS["knee_valgus_from_side"] == []
    own = load_exercise("lunge", EXERCISES_DIR).unobservable_keywords["knee_valgus_from_side"]
    assert any(k.isascii() for k in own) and any(not k.isascii() for k in own)
    for name in list_exercises(EXERCISES_DIR):
        if name == "lunge":
            continue
        rules = load_exercise(name, EXERCISES_DIR)
        assert "knee_valgus_from_side" not in rules.unobservable_keywords, name
        rule_id = rules.form_checks[0]["id"]
        for said in KNEE_VALGUS_TALK:
            assert _c2(name, rule_id, said) is None, (name, said)
    squat_front = "膝蓋往內夾了，蹲的時候膝蓋往外推"  # 深蹲正面拍的 knee_valgus：判得到，不擋
    assert _c2("squat", "knee_valgus", squat_front) is None


@pytest.mark.parametrize(
    "said", ["上身不要扭轉", "不要轉身", "Don't twist your torso", "Avoid rotating your torso"]
)
def test_c2_blocks_torso_rotation_talk_for_the_row(said):
    """划船的 unobservable 有 torso_rotation：補了中英文關鍵字後，講轉身、扭轉的句子要擋。"""
    hit = _c2("bent_over_row", "trunk_swing", said)
    assert hit is not None and "torso_rotation" in hit[1], said
