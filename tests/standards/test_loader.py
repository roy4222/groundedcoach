"""D4 載入：真的規則檔都過格式檢查；壞檔一律擋下並指出是哪一條；三種輸出的形狀。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.schema import VALUE_STATUS
from groundedcoach.standards.loader import list_exercises, load_standards, validate_all

FIX_DIR = Path(__file__).parent / "fixtures" / "exercises"
REAL = ("bicep_curl", "squat")
ARXIV = "https://arxiv.org/abs/2006.11718"
ACE_5241 = (
    "https://www.acefitness.org/resources/everyone/blog/5241/4-upper-body-movements-for-beginners/"
)


def _copy_fixture(tmp_path: Path) -> Path:
    shutil.copytree(FIX_DIR / "fixture_curl", tmp_path / "fixture_curl")
    return tmp_path / "fixture_curl"


def _edit(path: Path, fn) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# ---- repo 裡真的動作檔 ----


def test_repo_exercise_files_pass_the_format_check():
    """內容票（X5、D12a–d）的閘門：repo 裡每個 rules.json／questions.json 都要過。"""
    assert set(REAL) <= set(list_exercises(EXERCISES_DIR))
    assert validate_all(EXERCISES_DIR) == []


@pytest.mark.parametrize("exercise", REAL)
def test_real_rules_keep_midterm_values_and_carry_sources(exercise):
    raw = json.loads((EXERCISES_DIR / exercise / "rules.json").read_text(encoding="utf-8"))
    std = load_standards(exercise, EXERCISES_DIR)
    assert [r.rule_id for r in std.rules] == [fc["id"] for fc in raw["form_checks"]]
    for rule, fc in zip(std.rules, raw["form_checks"], strict=True):
        assert (rule.feature, rule.op, rule.value) == (fc["feature"], fc["op"], fc["value"])
        assert rule.value_status in VALUE_STATUS
        assert rule.source.url == fc["source"] and rule.source.url.startswith("https://")
        assert rule.source.read_at == fc["source_read_at"]
        assert list(rule.applicable_views) == fc["required_view"]


@pytest.mark.parametrize("exercise", REAL)
def test_midterm_loader_still_reads_the_files(exercise):
    """只增不改：期中的 counting.rules 照樣讀得進新增欄位後的檔。"""
    assert load_exercise(exercise, EXERCISES_DIR).form_checks


# ---- 擋下壞檔 ----


def test_rule_without_source_blocks_loading(tmp_path):
    ex = _copy_fixture(tmp_path)
    _edit(ex / "rules.json", lambda d: d["form_checks"][1].pop("source"))
    with pytest.raises(GCError) as e:
        load_standards("fixture_curl", tmp_path)
    assert "fixture_curl/rules.json: form_checks[1](trunk_swing): missing source" in str(e.value)
    assert str(tmp_path) not in str(e.value)  # 錯誤訊息不帶主機路徑


def test_question_with_unknown_rule_blocks_loading(tmp_path):
    ex = _copy_fixture(tmp_path)
    _edit(ex / "questions.json", lambda d: d["questions"][1].update(maps_to_rule="nope"))
    with pytest.raises(GCError, match=r"questions\[1\]\(upper_arm_swing\): maps_to_rule 'nope'"):
        load_standards("fixture_curl", tmp_path)


def test_invalid_json_names_the_file(tmp_path):
    ex = _copy_fixture(tmp_path)
    (ex / "questions.json").write_text("{", encoding="utf-8")
    with pytest.raises(GCError, match=r"fixture_curl/questions.json: invalid JSON"):
        load_standards("fixture_curl", tmp_path)


def test_validate_all_reports_every_broken_exercise(tmp_path):
    ex = _copy_fixture(tmp_path)
    _edit(ex / "rules.json", lambda d: d["form_checks"][0].pop("source_read_at"))
    other = tmp_path / "other_curl"
    shutil.copytree(ex, other)
    _edit(other / "rules.json", lambda d: d.update(exercise="other_curl"))
    _edit(other / "questions.json", lambda d: d.update(exercise="other_curl"))
    problems = validate_all(tmp_path)
    assert problems == [
        "fixture_curl/rules.json: form_checks[0](upper_arm_swing): missing source_read_at",
        "other_curl/rules.json: form_checks[0](upper_arm_swing): missing source_read_at",
    ]


@pytest.mark.parametrize("name", ["nope", "../bicep_curl", "Bicep_Curl", "", "a/b", "bicep curl"])
def test_unknown_or_bad_exercise_name(name):
    with pytest.raises(GCError, match="unknown exercise"):
        load_standards(name, EXERCISES_DIR)


def test_missing_questions_file_means_no_questions(tmp_path):
    ex = _copy_fixture(tmp_path)
    (ex / "questions.json").unlink()
    std = load_standards("fixture_curl", tmp_path)
    assert std.questions == () and std.questions_version is None
    assert std.questions_doc() == {
        "exercise": "fixture_curl",
        "questions_version": None,
        "questions": [],
    }


# ---- 三種輸出 ----


def test_rules_doc_shape():
    doc = load_standards("fixture_curl", FIX_DIR).rules_doc()
    assert doc["exercise"] == "fixture_curl" and doc["rules_version"] == "0.0.1"
    assert doc["unobservable"] == ["grip_type"]
    assert doc["rules"][1] == {
        "rule_id": "trunk_swing",
        "feature": "trunk_swing_deg",
        "op": ">",
        "value": 10,
        "value_status": "proposed",
        "source": {"url": ARXIV, "read_at": "2026-10-29"},
        "applicable_views": ["side", "34"],
        "required_joints": ["shoulder", "hip"],
        "message": {"zh": "測試用：身體擺動", "en": "Fixture: trunk swing"},
        "extra": {"or": [{"feature": "shoulder_shift_norm", "op": ">", "value": 0.10}]},
    }


def test_questions_doc_shape():
    doc = load_standards("fixture_curl", FIX_DIR).questions_doc()
    assert doc["exercise"] == "fixture_curl" and doc["questions_version"] == "0.0.1"
    assert [(q["question_id"], q["type"], q["maps_to_rule"]) for q in doc["questions"]] == [
        ("arm_visible", "noul", None),
        ("upper_arm_swing", "choice", "upper_arm_swing"),
        ("control", "score", "trunk_swing"),
    ]
    assert doc["questions"][2]["criteria"] == [
        "uncontrolled",
        "partly controlled",
        "fully controlled",
    ]
    assert doc["questions"][0]["source"] == {"url": ACE_5241, "read_at": "2026-12-11"}
    assert doc["questions"][0]["applicable_views"] == ["front", "side", "34"]


def test_sources_doc_lists_every_source_with_who_cites_it():
    doc = load_standards("fixture_curl", FIX_DIR).sources_doc()
    assert doc == {
        "exercise": "fixture_curl",
        "sources": [
            {
                "url": ARXIV,
                "read_at": "2026-10-29",
                "rule_ids": ["upper_arm_swing", "trunk_swing"],
                "question_ids": ["upper_arm_swing", "control"],
            },
            {
                "url": ACE_5241,
                "read_at": "2026-12-11",
                "rule_ids": [],
                "question_ids": ["arm_visible"],
            },
        ],
    }
